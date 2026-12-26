"""Passive thermal observations and read-only estimates for the planner."""

import asyncio
import logging
from collections import defaultdict
from datetime import timedelta
from heapq import merge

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

from .conditions import MISSING, number
from .const import DOMAIN, OUTDOOR, WATER, device_key
from .preheat import Comfort
from .thermal import MAX_GAP, MAX_RECORDS, SERIES, Reading, RoomModel

_LOGGER = logging.getLogger(__name__)
SIGNAL = f"{DOMAIN}_thermal"
ACTIVITY = {"heating": True, "preheating": True, "idle": False, "off": False}


def learning_store(hass, entry_id):
    return Store(
        hass, 1, f"{DOMAIN}.thermal.{entry_id}", private=True, atomic_writes=True
    )


def _degrees(value, unit=None):
    try:
        n = number(value)
    except ValueError:
        return None
    if unit == "°F":
        n = (n - 32) / 1.8
    elif unit == "K":
        n -= 273.15
    elif unit not in (None, "°C"):
        return None
    return round(n, 3) if -90 <= n <= 150 else None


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


def _watched(room):
    yield room["climate"]
    if room.get("temperature_sensor"):
        yield room["temperature_sensor"]
    yield from room["contacts"]


def _activity(state):
    if not state or state.state in MISSING:
        return None
    action = state.attributes.get("hvac_action")
    return ACTIVITY.get(action) if isinstance(action, str) else None


def _other_heating(config, room, get):
    """Count reported activity only, never infer it from heat mode."""
    known = [
        active
        for other in config["rooms"]
        if other["id"] != room["id"]
        and (active := _activity(get(other["climate"]))) is not None
    ]
    return sum(known) if known else None


def _affected(watched, models, water, entity, before, after):
    """Split active intervals on flow temperature or another room's activity change."""
    keys = watched.get(entity, set())
    if entity == water or (
        entity.startswith("climate.") and _activity(before) != _activity(after)
    ):
        return keys | {key for key, model in models.items() if model.rise}
    return keys


def _interruption(room, get, climate, decision):
    if not climate or climate.state in MISSING:
        return "unavailable"
    if climate.state != "heat":
        return "mode"
    if not decision or decision.get("manual") is not False:
        return "manual" if decision and decision.get("manual") else "unavailable"
    if decision.get("enabled") is False:
        return "disabled"
    # Older Recorder entries may only have the error message.
    if decision.get("fault", decision.get("error")):
        return "fault"
    if decision.get("contact"):
        return "opening"
    for entity in room["contacts"]:
        state = get(entity)
        if not state or state.state != "off":
            return "opening" if state and state.state == "on" else "unavailable"
    return None


def _observe(model, room, config, get, stamp, decision, *, live=False):
    """Use exactly the same eligibility rules for Recorder and live events."""
    climate = get(room["climate"])
    if reason := _interruption(room, get, climate, decision):
        model.interrupt(reason)
        return False
    if decision.get("error"):
        # Stabilization hold. Keep the last confirmed setpoint and ignore
        # provisional readings until the controller releases the hold.
        return False
    target = _degrees(decision.get("target"))
    actual = _degrees(climate.attributes.get("temperature"))
    if target is None or actual is None:
        model.interrupt("unconfirmed")
        return False
    if decision.get("pending") or actual != target or decision.get("actual") != target:
        # Recorder and live events may report the lower valve setting first.
        lower = min(actual, target)
        if model.confirmed and lower < model.confirmed.target:
            point = _reading(room, config, get, stamp, lower, live)
            if point is None:
                model.interrupt("temperature")
            else:
                model.pending_drop(point)
            return False
        model.interrupt("unconfirmed", awaiting_confirmation=True)
        return False
    others = (
        _other_heating(config, room, get)
        if model.rise or (model.confirmed and target > model.confirmed.target)
        else None
    )
    point = _reading(room, config, get, stamp, target, live, others)
    if point is None:
        confirmed = model.confirmed
        model.interrupt("temperature")
        if confirmed and target > confirmed.target:
            model.skip(stamp, "temperature")
        return False
    return model.observe(point)


def _reading(room, config, get, stamp, target, live, others=None):
    climate = get(room["climate"])
    probe = room.get("temperature_sensor")
    source = get(probe) if probe else climate
    if not climate or climate.state in MISSING or not source:
        return None
    valve = _degrees(climate.attributes.get("current_temperature"))
    air = _sensor(get, probe) if probe else valve
    reported = source.last_reported if live else source.last_updated
    if air is None or not -20 <= air <= 60 or stamp - reported.timestamp() > MAX_GAP:
        return None
    return Reading(
        stamp,
        air,
        target,
        _activity(climate),
        valve if probe else None,
        _sensor(get, config.get(OUTDOOR)),
        _sensor(get, config.get(WATER)),
        others,
        min(stamp, reported.timestamp()),
    )


def _replay_day(hass, config, specs, models, states, start, end):
    """One bounded shared query per day, including attribute-only changes."""
    from homeassistant.components.recorder.history import get_significant_states

    watched = defaultdict(set)
    context = {config.get(OUTDOOR), config.get(WATER)} - {None, ""}
    context.update(r["climate"] for r in config["rooms"])
    for key, (room, source) in specs.items():
        for entity in (*_watched(room), source):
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
        keys = _affected(
            watched,
            models,
            config.get(WATER),
            state.entity_id,
            states.get(state.entity_id),
            state,
        )
        states[state.entity_id] = state
        for key in keys:
            room, source = specs[key]
            decision = states.get(source)
            if (
                not decision
                or decision.state in (*MISSING, "disabled", "manual")
                or decision.attributes.get("room_id") != key
            ):
                reason = decision.state if decision else None
                models[key].interrupt(
                    reason if reason in ("manual", "disabled") else "unavailable"
                )
                continue
            _observe(
                models[key],
                room,
                config,
                states.get,
                state.last_updated.timestamp(),
                decision.attributes,
            )


def _live_state(model):
    """Compare visible changes without pushing every boiler event to the panel."""
    reading, rise = model.previous, model.rise
    cooling = (
        (reading.air, reading.outdoor) if reading and model.history["cooling"] else None
    )
    return (
        reading is not None,
        cooling,
        model.slow_heating,
        rise.start.time if rise else None,
        rise.reached if rise else None,
        rise.revised if rise else None,
        (rise.progress["gain"], len(rise.levels)) if rise and rise.progress else None,
    )


class Learning:
    def __init__(self, manager):
        self.manager = manager
        self.hass = manager.hass
        self.store = learning_store(self.hass, manager.entry_id)
        self.models = {}
        self.comfort = {}
        self.plans = {}
        self.last_stop = {}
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
                    if not current.last_skipped:
                        current.last_skipped = model.last_skipped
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
        comfort = {}
        for key, room in rooms.items():
            previous = self.rooms.get(key)
            if previous and _identity(room) == _identity(previous):
                models[key] = self.models[key]
                comfort[key] = self.comfort[key]
                if models[key].rise and self.config.get(WATER) != config.get(WATER):
                    # Preserve completed cycles, but never average two different probes.
                    models[key].interrupt("water_sensor")
            else:
                self.loading.discard(key)
                saved = stored.get(key) if stored is not None else None
                if isinstance(saved, dict) and saved.get("identity") == _identity(room):
                    models[key] = RoomModel(
                        saved.get("history"), saved.get("last_skipped")
                    )
                    comfort[key] = Comfort(saved.get("comfort"))
                else:
                    models[key] = RoomModel()
                    comfort[key] = Comfort()
                    if stored is not None and saved is None:
                        self.loading.add(key)
            for entity in _watched(room):
                watched[entity].add(key)
        self.config, self.rooms, self.models = config, rooms, models
        self.comfort = comfort
        self.plans.clear()
        self.last_stop.clear()
        self.loading.intersection_update(rooms)
        if watched:
            water = config.get(WATER)
            entities = set(watched)
            if water:
                entities.add(water)

            @callback
            def change(event):
                entity = event.data["entity_id"]
                state = event.data["new_state"]
                keys = _affected(
                    watched, self.models, water, entity, event.data["old_state"], state
                )
                # Even a brief opening must interrupt the cycle if the state
                # has already changed back by the time the event is processed.
                if entity in watched and (
                    not state
                    or state.state in MISSING
                    or (entity.startswith("binary_sensor.") and state.state != "off")
                ):
                    reason = "unavailable"
                    if entity.startswith("sensor."):
                        reason = "temperature"
                    elif state and state.state == "on":
                        reason = "opening"
                    dirty = False
                    for key in watched[entity]:
                        model = self.models[key]
                        dirty |= model.rise is not None
                        model.interrupt(reason)
                        dirty |= self.comfort[key].interrupt()
                    if dirty:
                        self.changed()
                    else:
                        async_dispatcher_send(self.hass, SIGNAL)
                    keys = keys - watched[entity]
                if keys:
                    self.sample(keys, event.time_fired_timestamp)

            self.watch = async_track_state_change_event(self.hass, entities, change)
        if stored is None:
            self.changed()

    def plan_start(self, room, stamp, due, target, vacation, limit):
        key = room["id"]

        def predict():
            # Once the fixed fallback has restarted the schedule, a warmer
            # room must not bring the vacation setpoint back into effect.
            previous = self.manager.ctrl.status.get(key, {})
            if (
                vacation
                and previous.get("source") == "anticipation"
                and (previous.get("preheat") or {}).get("due") == due
            ):
                return None
            reading = _reading(
                room, self.manager.config, self.hass.states.get, stamp, target, True
            )
            if reading is None or key in self.loading:
                return None
            return self.models[key].predict(reading)

        return self.comfort[key].plan(stamp, due, target, vacation, limit, predict)

    def plan_stop(self, room, stamp, change, target, following):
        key = room["id"]
        previous = self.manager.ctrl.status.get(key, {})
        if (
            key in self.loading
            or previous.get("manual") is not False
            or previous.get("error")
            or not previous.get("enabled")
        ):
            return False
        get = self.hass.states.get
        point = _reading(room, self.manager.config, get, stamp, target, True)
        if not point or get(room["climate"]).state != "heat":
            return False
        active = previous.get("source") == "prestop"
        if active:
            if (
                previous["next"] != change.isoformat()
                or previous["target"] != following
            ):
                return False
        elif (
            self.last_stop.get(key) == change.isoformat()
            or previous.get("pending")
            or previous.get("target") != target
            or _degrees(get(room["climate"]).attributes.get("temperature")) != target
        ):
            return False
        return self.models[key].can_coast(
            point, change.timestamp() - stamp, active=active
        )

    def sent(self, key, plan, stamp):
        self.comfort[key].sent(plan, stamp)
        self.changed()

    @callback
    def sync(self):
        if self.manager.config is not self.config:
            self.reconfigure()
        self.sample(self.rooms, dt_util.utcnow().timestamp())

    @callback
    def tick(self, now):
        self.sample(self.rooms, now.timestamp(), refresh=True)

    def sample(self, keys, stamp, *, refresh=False):
        ctrl = self.manager.ctrl
        if not self.manager.active or ctrl.startup_until is not None:
            return
        dirty = update = False
        for key in keys:
            model = self.models[key]
            before = _live_state(model)
            skipped = model.last_skipped
            dirty |= _observe(
                model,
                self.rooms[key],
                self.config,
                self.hass.states.get,
                stamp,
                ctrl.status.get(key),
                live=True,
            )
            update |= before != _live_state(model) or (
                refresh and model.rise is not None
            )
            dirty |= skipped is not model.last_skipped
            status = ctrl.status.get(key, {})
            if status.get("source") == "prestop":
                # Once comfort is restored, never alternate setpoints for this slot.
                self.last_stop[key] = status["next"]
            if self.comfort[key].rows:
                dirty |= self.comfort[key].observe(stamp, status, model.previous)
            if self.plans.get(key) != status.get("preheat"):
                self.plans[key] = status.get("preheat")
                update = True
        if dirty:
            self.changed()
        elif update:
            async_dispatcher_send(self.hass, SIGNAL)

    def data(self):
        return {
            key: {
                "identity": _identity(self.rooms[key]),
                "comfort": self.comfort[key].data(),
                "last_skipped": model.last_skipped,
                "history": {k: list(rows) for k, rows in model.history.items()},
            }
            for key, model in self.models.items()
            if key not in self.loading
        }

    def changed(self):
        self.store.async_delay_save(self.data, 30)
        async_dispatcher_send(self.hass, SIGNAL)

    def summary(self, room_id=None):
        return {
            key: {
                **model.summary(),
                "loading": key in self.loading,
                "observing": model.previous is not None,
                "preheat": {
                    **self.comfort[key].summary(),
                    "plan": self.plans.get(key),
                }
                if self.rooms[key].get("preheat") or self.comfort[key].rows
                else None,
            }
            for key, model in self.models.items()
            if room_id is None or key == room_id
        }

    async def reset(self, key):
        if key not in self.models:
            raise ValueError("Pièce inconnue")
        self.models[key] = RoomModel()
        self.comfort[key] = Comfort()
        self.loading.discard(key)
        if self.rooms[key].get("preheat") or self.rooms[key].get("prestop"):
            await self.manager.ctrl.async_recalculate(key)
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
