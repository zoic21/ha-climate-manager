"""Read-only thermal observer. Its history and lifecycle are separate from control."""

import asyncio
import logging
from collections import defaultdict
from datetime import timedelta
from heapq import merge
from math import isfinite

from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import (
    async_dispatcher_connect,
    async_dispatcher_send,
)
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.recorder import DATA_INSTANCE, get_instance
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .conditions import MISSING
from .const import DOMAIN, OUTDOOR, WATER, device_key
from .thermal import MAX_GAP, MAX_RECORDS, SERIES, Reading, RoomModel

_LOGGER = logging.getLogger(__name__)
SIGNAL = f"{DOMAIN}_thermal"


def learning_store(hass, entry_id):
    return Store(
        hass, 1, f"{DOMAIN}.thermal.{entry_id}", private=True, atomic_writes=True
    )


def _degrees(value, unit=None):
    if isinstance(value, bool):
        return None
    try:
        n = float(value)
    except ValueError, TypeError, OverflowError:
        return None
    if unit == "°F":
        n = (n - 32) / 1.8
    elif unit == "K":
        n -= 273.15
    elif unit not in (None, "°C"):
        return None
    return round(n, 3) if isfinite(n) and -90 <= n <= 150 else None


def _sensor(get, entity):
    state = get(entity) if entity else None
    return (
        _degrees(state.state, state.attributes.get("unit_of_measurement"))
        if state
        else None
    )


def _identity(room):
    return [
        room["climate"],
        room.get("temperature_sensor") or "",
        sorted(room["contacts"]),
    ]


def _other_heating(config, room, get):
    """Count reported activity only, never infer it from heat mode."""
    count = 0
    known = False
    for other in config["rooms"]:
        if other["id"] == room["id"] or not (s := get(other["climate"])):
            continue
        if s.state in MISSING:
            continue
        action = s.attributes.get("hvac_action")
        if action in ("heating", "preheating", "idle", "off"):
            known = True
            count += action in ("heating", "preheating")
    return count if known else None


def _observe(model, room, config, get, stamp, decision, *, live=False):
    """Use exactly the same eligibility rules for Recorder and live events."""
    climate = get(room["climate"])
    probe = room.get("temperature_sensor")
    source = get(probe) if probe else climate
    if (
        not climate
        or climate.state != "heat"
        or not source
        or not decision
        or decision.get("manual") is not False
        or decision.get("enabled") is False
        or decision.get("fault")
        or decision.get("contact")
        or decision.get("error")
        or any(
            not (s := get(entity)) or s.state != "off" for entity in room["contacts"]
        )
    ):
        model.interrupt()
        return False
    valve = _degrees(climate.attributes.get("current_temperature"))
    air = _sensor(get, probe) if probe else valve
    reported = source.last_reported if live else source.last_updated
    if air is None or not -20 <= air <= 60 or stamp - reported.timestamp() > MAX_GAP:
        model.interrupt()
        return False
    target = _degrees(decision.get("target"))
    actual = _degrees(climate.attributes.get("temperature"))
    if target is None or actual is None:
        model.interrupt()
        return False
    if decision.get("pending") or actual != target or decision.get("actual") != target:
        model.interrupt(awaiting_confirmation=True)
        return False
    action = climate.attributes.get("hvac_action")
    heating = (
        True
        if action in ("heating", "preheating")
        else False
        if action in ("idle", "off")
        else None
    )
    return model.observe(
        Reading(
            stamp,
            air,
            target,
            heating,
            valve,
            _sensor(get, config.get(OUTDOOR)),
            _sensor(get, config.get(WATER)),
            _other_heating(config, room, get)
            if model.confirmed and target > model.confirmed.target
            else None,
        )
    )


def _replay_day(hass, config, specs, models, states, start, end):
    """One bounded shared query per day, including attribute-only changes."""
    from homeassistant.components.recorder.history import get_significant_states

    watched = defaultdict(set)
    context = {config.get(OUTDOOR), config.get(WATER)} - {None, ""}
    context.update(r["climate"] for r in config["rooms"])
    for key, (room, source) in specs.items():
        for entity in (
            room["climate"],
            room.get("temperature_sensor"),
            source,
            *room["contacts"],
        ):
            if entity:
                watched[entity].add(key)
    history = get_significant_states(
        hass,
        start,
        end,
        sorted(context | watched.keys()),
        include_start_time_state=not states,
        significant_changes_only=False,
    )
    for state in merge(*history.values(), key=lambda s: s.last_updated):
        states[state.entity_id] = state
        for key in watched.get(state.entity_id, ()):
            room, source = specs[key]
            decision = states.get(source)
            if (
                not decision
                or decision.state in (*MISSING, "disabled", "manual")
                or decision.attributes.get("room_id") != key
            ):
                models[key].interrupt()
                continue
            _observe(
                models[key],
                room,
                config,
                states.get,
                state.last_updated.timestamp(),
                decision.attributes,
            )


class Learning:
    def __init__(self, manager):
        self.manager = manager
        self.hass = manager.hass
        self.store = learning_store(self.hass, manager.entry_id)
        self.models = {}
        self.rooms = {}
        self.listeners = []
        self.watch = None
        self.replay = None
        self.loading = set()
        self.config = None

    async def start(self):
        try:
            stored = await self.store.async_load() or {}
        except Exception:
            _LOGGER.exception(
                "Historique thermique illisible, reprise avec des observations vides"
            )
            stored = {}
        self.reconfigure(stored if isinstance(stored, dict) else {})
        self.listeners = [
            async_dispatcher_connect(self.hass, DOMAIN, self.sync),
            async_track_time_interval(self.hass, self.tick, timedelta(minutes=5)),
            async_at_started(self.hass, self._seed),
        ]
        self.sync()

    @callback
    def _seed(self, hass):
        if not self.loading:
            return
        if DATA_INSTANCE not in hass.data:
            self.loading.clear()
            self.changed()
            return
        registry = er.async_get(hass)
        specs = {}
        for key in self.loading:
            source = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{device_key(self.manager.entry_id, key)}:source"
            )
            if source:
                specs[key] = (self.rooms[key], source)
        if not specs:
            self.loading.clear()
            self.changed()
            return
        self.replay = hass.async_create_background_task(
            self._backfill(specs, self.models.copy(), self.config),
            "Climate Manager · historique thermique",
        )

    async def _backfill(self, specs, originals, config):
        models = {k: RoomModel() for k in specs}
        states = {}
        try:
            end = dt_util.utcnow()
            recorder = get_instance(self.hass)
            for days in range(7, 0, -1):
                start = end - timedelta(days=days)
                await recorder.async_add_executor_job(
                    _replay_day,
                    self.hass,
                    config,
                    specs,
                    models,
                    states,
                    start,
                    start + timedelta(days=1),
                )
            for key, model in models.items():
                current = self.models.get(key)
                if current is originals[key]:
                    for field in SERIES:
                        current.history[field] = (
                            model.history[field] + current.history[field]
                        )[-MAX_RECORDS:]
        except Exception:
            _LOGGER.exception(
                "Historique thermique indisponible, poursuite en temps réel"
            )
        # A cancelled replay should be tried again on the next startup.
        self.loading.clear()
        self.changed()

    def reconfigure(self, stored=None):
        config = self.manager.config
        rooms = {r["id"]: r for r in config["rooms"]}
        if self.watch:
            self.watch()
            self.watch = None
        watched = defaultdict(set)
        models = {}
        for key, room in rooms.items():
            previous = self.rooms.get(key)
            if previous and _identity(room) == _identity(previous):
                models[key] = self.models[key]
            else:
                self.loading.discard(key)
                saved = stored.get(key) if stored is not None else None
                if isinstance(saved, dict) and saved.get("identity") == _identity(room):
                    models[key] = RoomModel(saved.get("history"))
                else:
                    models[key] = RoomModel()
                    if stored is not None and saved is None:
                        self.loading.add(key)
            for entity in (
                room["climate"],
                room.get("temperature_sensor"),
                *room["contacts"],
            ):
                if entity:
                    watched[entity].add(key)
        self.config, self.rooms, self.models = config, rooms, models
        self.loading.intersection_update(rooms)
        if watched:

            @callback
            def change(event):
                entity = event.data["entity_id"]
                state = event.data["new_state"]
                interrupted = False
                for key in watched[entity]:
                    if (
                        not state
                        or state.state in MISSING
                        or (entity in rooms[key]["contacts"] and state.state != "off")
                    ):
                        interrupted |= self.models[key].previous is not None
                        self.models[key].interrupt()
                self.sample(watched[entity], event.time_fired_timestamp)
                if interrupted:
                    async_dispatcher_send(self.hass, SIGNAL)

            self.watch = async_track_state_change_event(self.hass, watched, change)
        if stored is None:
            self.changed()

    @callback
    def sync(self):
        if self.manager.config is not self.config:
            self.reconfigure()
        self.tick(dt_util.utcnow())

    @callback
    def tick(self, now):
        self.sample(self.rooms, now.timestamp())

    def sample(self, keys, stamp):
        ctrl = self.manager.ctrl
        if not self.manager.active or ctrl.startup_until is not None:
            return
        dirty = update = False
        for key in keys:
            model = self.models[key]
            previous = model.rise
            active = model.previous is not None
            dirty |= _observe(
                model,
                self.rooms[key],
                self.config,
                self.hass.states.get,
                stamp,
                ctrl.status.get(key),
                live=True,
            )
            update |= previous is not model.rise or active != (
                model.previous is not None
            )
        if dirty:
            self.changed()
        elif update:
            async_dispatcher_send(self.hass, SIGNAL)

    def data(self):
        return {
            key: {
                "identity": _identity(self.rooms[key]),
                "history": {k: list(rows) for k, rows in model.history.items()},
            }
            for key, model in self.models.items()
            if key not in self.loading
        }

    def changed(self):
        self.store.async_delay_save(self.data, 30)
        async_dispatcher_send(self.hass, SIGNAL)

    def summary(self):
        return {
            key: {
                **model.summary(),
                "loading": key in self.loading,
                "observing": model.previous is not None,
            }
            for key, model in self.models.items()
        }

    async def reset(self, key):
        if key not in self.models:
            raise ValueError("Pièce inconnue")
        self.models[key] = RoomModel()
        self.loading.discard(key)
        self.sample([key], dt_util.utcnow().timestamp())
        await self.store.async_save(self.data())
        async_dispatcher_send(self.hass, SIGNAL)

    async def stop(self):
        for unsubscribe in self.listeners:
            unsubscribe()
        if self.watch:
            self.watch()
        if self.replay and not self.replay.done():
            self.replay.cancel()
            await asyncio.gather(self.replay, return_exceptions=True)
        await self.store.async_save(self.data())
