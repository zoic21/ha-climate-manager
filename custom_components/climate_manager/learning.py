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
from .const import DOMAIN, OUTDOOR, device_key
from .controller import DEVICE_WAIT, MODE_WAIT
from .preheat import Comfort
from .thermal import MAX_GAP, Reading, RoomModel

_LOGGER = logging.getLogger(__name__)
SIGNAL = f"{DOMAIN}_thermal"
ACTIVITY = {"heating": True, "preheating": True, "idle": False, "off": False}
# Older Recorder events only contain the display text.
LEGACY_WAITS = {DEVICE_WAIT: "device", MODE_WAIT: "mode"}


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


def _contact_reason(state):
    if not state or state.state not in ("on", "off"):
        return "Contact indisponible"
    return "Fenêtre ouverte" if state.state == "on" else None


def _observe(model, room, config, get, stamp, decision, *, live=False):
    """Apply identical eligibility rules to Recorder and live readings."""
    if not decision:
        return model.interrupt("En attente du pilotage")
    if decision.get("enabled") is False:
        return model.interrupt("Pilotage global désactivé")
    if decision.get("manual") is not False:
        return model.interrupt("Pilotage manuel")
    if decision.get("contact"):
        return model.interrupt(decision["contact"])
    error = decision.get("error")
    wait = decision.get("wait_reason") or LEGACY_WAITS.get(error)
    if wait == "device":
        return model.interrupt("Stabilisation du thermostat")
    if decision.get("fault") or (error and wait != "mode"):
        return model.interrupt(error or "Défaut de pilotage")

    for entity in room["contacts"]:
        if reason := _contact_reason(get(entity)):
            return model.interrupt(reason)
    climate = get(room["climate"])
    if not climate or climate.state in MISSING:
        return model.interrupt("Thermostat indisponible")
    if climate.state != "heat":
        return model.interrupt("Thermostat hors mode chauffage")
    target = _degrees(decision.get("target"))
    actual = _degrees(climate.attributes.get("temperature"))
    if target is None or actual is None:
        return model.interrupt("Consigne indisponible")
    mode_transition = wait == "mode" or model.mode_wait
    if decision.get("pending") or actual != target or decision.get("actual") != target:
        # Never integrate the acknowledgement delay or split a continued run.
        # HA can deliver the valve's combined setpoint/idle echo before the
        # controller has cleared its pending flag.
        activity = _activity(climate)
        echo = decision.get("pending") and actual == target and activity is False
        return model.interrupt(
            error or "Confirmation de la consigne en attente",
            pending=not mode_transition and (activity is True or echo),
        )
    point, reason = _reading(room, config, get, stamp, target, live)
    if point is None:
        return model.interrupt(reason)

    # A house mode change holds commands for one minute. Keep the last
    # confirmed reading only while the same physical interval continues.
    if mode_transition:
        previous = model.previous
        if not (
            previous
            and point.heating is not None
            and previous.heating == point.heating
            and previous.target == target
            and stamp - previous.time <= MAX_GAP
        ):
            model.interrupt(error)
        if wait == "mode":
            model.mode_wait = True
            model.pause_reason = MODE_WAIT
            return False
    return model.observe(point)


def _reading(room, config, get, stamp, target, live):
    climate = get(room["climate"])
    probe = room.get("temperature_sensor")
    source = get(probe) if probe else climate
    if not climate or climate.state in MISSING:
        return None, "Thermostat indisponible"
    if not source:
        return None, "Sonde d’ambiance indisponible"
    air = (
        _sensor(get, probe)
        if probe
        else _degrees(climate.attributes.get("current_temperature"))
    )
    reported = source.last_reported if live else source.last_updated
    if air is None or not -20 <= air <= 60:
        return None, "Température ambiante indisponible"
    if stamp - reported.timestamp() > MAX_GAP:
        return None, "Température ambiante non actualisée depuis plus de 45 min"
    return Reading(
        stamp,
        air,
        target,
        _activity(climate),
        _sensor(get, config.get(OUTDOOR)),
        min(stamp, reported.timestamp()),
    ), None


def _replay_day(hass, config, specs, models, states, start, end):
    """One bounded shared query per day, including attribute-only changes."""
    from homeassistant.components.recorder.history import get_significant_states

    watched = defaultdict(set)
    context = {config.get(OUTDOOR)} - {None, ""}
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


def _live_state(model):
    if model.pause_reason:
        return model.pause_reason
    point = model.previous
    return (
        (
            point.air,
            point.target,
            point.outdoor,
            point.heating,
            bool(model.heating and model.heating.holding),
            model.slow_heating,
            bool(model.rest and model.rest.external_gain),
        )
        if point
        else None
    )


class Learning:
    def __init__(self, manager):
        self.manager = manager
        self.hass = manager.hass
        self.store = learning_store(self.hass, manager.entry_id)
        self.models = {}
        self.comfort = {}
        self.plans = {}
        self.rooms = {}
        self.listeners = []
        self.watch = None
        self.replay = None
        self.loading = set()
        # Persist the scope until a successful replay, including across shutdowns.
        self.backfill = {}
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
        registry = er.async_get(hass)
        specs = {}
        for key in self.loading:
            source = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{device_key(self.manager.entry_id, key)}:source"
            )
            if source:
                specs[key] = (self.rooms[key], source)
        if not specs or DATA_INSTANCE not in hass.data:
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
                    current.prepend(model, heating_only=self.backfill[key] == "heating")
                    self.backfill.pop(key)
        except Exception:
            _LOGGER.exception(
                "Historique thermique indisponible, poursuite en temps réel"
            )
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
            else:
                self.loading.discard(key)
                self.backfill.pop(key, None)
                saved = stored.get(key) if stored is not None else None
                if isinstance(saved, dict) and saved.get("identity") == _identity(room):
                    history = saved.get("history")
                    models[key] = RoomModel(history)
                    if isinstance(history, dict) and "heating" not in history:
                        self.backfill[key] = "heating"
                    elif saved.get("backfill") in ("all", "heating"):
                        self.backfill[key] = saved["backfill"]
                    comfort[key] = Comfort(saved.get("comfort"))
                else:
                    models[key] = RoomModel()
                    comfort[key] = Comfort()
                    if stored is not None and saved is None:
                        self.backfill[key] = "all"
                if key in self.backfill:
                    self.loading.add(key)
            for entity in _watched(room):
                watched[entity].add(key)
        self.config, self.rooms, self.models = config, rooms, models
        self.comfort = comfort
        self.plans.clear()
        self.loading.intersection_update(rooms)
        for key in self.backfill.keys() - rooms.keys():
            del self.backfill[key]
        if watched:

            @callback
            def change(event):
                entity = event.data["entity_id"]
                state = event.data["new_state"]
                keys = watched[entity]
                # Do not lose brief openings when several events are coalesced.
                reason = None
                if entity.startswith("binary_sensor."):
                    reason = _contact_reason(state)
                elif not state or state.state in MISSING:
                    reason = (
                        "Thermostat indisponible"
                        if entity.startswith("climate.")
                        else "Température ambiante indisponible"
                    )
                if reason:
                    dirty = False
                    for key in keys:
                        self.models[key].interrupt(reason)
                        dirty |= self.comfort[key].interrupt()
                    if dirty:
                        self.changed()
                    else:
                        async_dispatcher_send(self.hass, SIGNAL)
                    return
                self.sample(keys, event.time_fired_timestamp)

            self.watch = async_track_state_change_event(self.hass, set(watched), change)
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
            reading, _ = _reading(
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
        point, _ = _reading(room, self.manager.config, get, stamp, target, True)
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
            self.manager.ctrl.planners[key].last_stop == change.isoformat()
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
        if not self.manager.active:
            return
        if ctrl.startup_until is not None:
            for key in keys:
                self.models[key].interrupt("Démarrage de Home Assistant")
            return
        dirty = update = False
        for key in keys:
            model = self.models[key]
            before = _live_state(model)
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
                refresh and model.heating is not None
            )
            status = ctrl.status.get(key, {})
            if self.comfort[key].rows and not (model.mode_wait and model.previous):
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
                "backfill": self.backfill.get(key),
                "history": {k: list(rows) for k, rows in model.history.items()},
            }
            for key, model in self.models.items()
        }

    def changed(self):
        self.store.async_delay_save(self.data, 30)
        async_dispatcher_send(self.hass, SIGNAL)

    def summary(self, room_id=None, *, compact=False):
        result = {}
        for key, model in self.models.items():
            if room_id is not None and room_id != key:
                continue
            data = model.summary(compact=compact)
            data["loading"] = key in self.loading
            if not compact:
                data["preheat"] = (
                    {
                        **self.comfort[key].summary(),
                        "plan": self.plans.get(key),
                    }
                    if self.rooms[key].get("preheat") or self.comfort[key].rows
                    else None
                )
            result[key] = data
        return result

    async def reset(self, key):
        if key not in self.models:
            raise ValueError("Pièce inconnue")
        self.models[key] = RoomModel()
        self.comfort[key] = Comfort()
        self.loading.discard(key)
        self.backfill.pop(key, None)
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
