"""Passive thermal observations and read-only estimates for the planner."""

import asyncio
import logging
from collections import defaultdict, deque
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

from .conditions import MISSING
from .const import DOMAIN, OUTDOOR, device_key
from .measurements import degrees as _degrees
from .measurements import measure, probes
from .preheat import Comfort
from .thermal import HOUR, MAX_GAP, MAX_RECORDS, MINUTE, Reading, RoomModel

_LOGGER = logging.getLogger(__name__)
SIGNAL = f"{DOMAIN}_thermal"
HISTORY_DAYS = 14
ACTIVITY = {"heating": True, "preheating": True, "idle": False, "off": False}
# The previous release recorded mode waits during rule transitions.
MODE_WAIT = "Stabilisation de la règle commune"


def learning_store(hass, entry_id):
    return Store(
        hass, 1, f"{DOMAIN}.thermal.{entry_id}", private=True, atomic_writes=True
    )


def _sensor(get, entity):
    state = get(entity) if entity else None
    return (
        _degrees(state.state, state.attributes.get("unit_of_measurement"))
        if state
        else None
    )


def _identity(room):
    sensors = sorted(probes(room))
    return [
        room["climate"],
        sensors if len(sensors) > 1 else next(iter(sensors), ""),
        sorted(room["contacts"]),
    ]


def learning_entities(room):
    """Room-specific observations used by the thermal model."""
    yield room["climate"]
    yield from probes(room)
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
    if decision.get("source") == "gap":
        return model.interrupt("Aucune consigne automatique")
    if decision.get("contact"):
        return model.interrupt(decision["contact"])
    error = decision.get("error")
    wait = decision.get("wait_reason")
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

    # Historical decisions can include the former one-minute rule hold.
    if mode_transition:
        previous = model.previous
        if not (
            previous
            and point.heating is not None
            and previous.heating == point.heating
            and previous.target == target
            and point.follows(previous)
        ):
            model.interrupt(error)
        if wait == "mode":
            model.mode_wait = True
            model.pause_reason = MODE_WAIT
            return False
    return model.observe(point)


def _reading(room, config, get, stamp, target, live):
    climate = get(room["climate"])
    if not climate or climate.state in MISSING:
        return None, "Thermostat indisponible"
    sources = ()
    if sensors := probes(room):
        measurement = measure(room, get, stamp, live=live)
        air = measurement.value
        reported = measurement.reported
        sources = tuple(sorted(set(sensors) - measurement.excluded.keys()))
    else:
        air = _degrees(climate.attributes.get("current_temperature"))
        reported = (climate.last_reported if live else climate.last_updated).timestamp()
    if air is None or not -20 <= air <= 60:
        return None, "Température ambiante indisponible"
    if stamp - reported > MAX_GAP:
        return None, "Température ambiante non actualisée depuis plus de 45 min"
    return Reading(
        stamp,
        air,
        target,
        _activity(climate),
        _sensor(get, config.get(OUTDOOR)),
        min(stamp, reported),
        sources,
    ), None


def _recalculation_summary(saved):
    """Only restore the bounded counters exposed to the room panel."""
    if not isinstance(saved, dict):
        return None
    limits = {
        "time": 253_402_300_799,
        "recalculated": MAX_RECORDS,
        "cooling_recalculated": MAX_RECORDS,
        "maintenance": MAX_RECORDS,
        "heating_found": MAX_RECORDS,
        "cooling_found": MAX_RECORDS,
    }
    for key, limit in limits.items():
        if type(saved.get(key)) is not int or not 0 <= saved[key] <= limit:
            return None
    return {key: saved[key] for key in limits}


def _cooling_start(row):
    return row["time"] - row.get("hours", 1) * HOUR


def _cooling_cutoff(model):
    if model.rest and model.rest.baseline:
        return model.rest.baseline.observed
    return float("inf")


class _ThermalReplay(RoomModel):
    """Run the same model in isolation. Only a confirmed stop closes a cycle."""

    def __init__(self, current):
        super().__init__()
        self.completed = deque(maxlen=MAX_RECORDS)
        # A live window replaces its row. Never overwrite one that changed
        # during the query, even if it ended before Recorder caught up.
        rows = current.history["heating"]
        self.originals = {row["started"]: row for row in rows}
        self.original_cooling = {r["time"]: r for r in current.history["cooling"]}
        self.cooling_cutoff = _cooling_cutoff(current)
        self.active = current.heating.cycle if current.heating else None
        if rows and "durations" in rows[-1]:
            self.active = rows[-1]["started"]
        self.from_idle = False

    def observe(self, point):
        heat, previous = self.heating, self.previous
        continuous = previous is not None and point.follows(previous)
        changed = super().observe(point)
        if self.heating and self.heating is not heat:
            self.from_idle = continuous and previous.heating is False
        if (
            heat
            and continuous
            and point.heating is False
            and (self.originals or self.from_idle)
            and (heat.totals or heat.holding)
        ):
            # A confirmed maintenance-only run has no rate. A missing reading
            # or interruption must never be treated as evidence of maintenance.
            row = self.history["heating"][-1] if heat.totals else None
            self.completed.append((heat.cycle, point.observed, row, self.from_idle))
        return changed

    def apply(self, current, since, *, upgrade=False):
        result = self._apply_heating(current, since, upgrade)
        if upgrade:
            # The old store already contains valid observations. Fill gaps from
            # Recorder without duplicating intervals or touching the live tail.
            for series, spacing in (("cooling", HOUR), ("peaks", 30 * MINUTE)):
                saved = current.history[series]
                extra = [
                    row
                    for row in self.history[series]
                    if all(abs(row["time"] - old["time"]) >= spacing for old in saved)
                ]
                current.history[series] = sorted(
                    saved + extra, key=lambda r: r["time"]
                )[-MAX_RECORDS:]
        else:
            result["cooling_recalculated"] = self._apply_cooling(current, since)
            current.last_recalculation = {
                **result,
                "time": int(dt_util.utcnow().timestamp()),
                "heating_found": len(self.completed),
                "cooling_found": len(self.history["cooling"]),
            }
        return result

    def _apply_cooling(self, current, since):
        """Refit complete windows and fill gaps without counting an interval twice."""
        saved = current.history["cooling"]
        cutoff = min(self.cooling_cutoff, _cooling_cutoff(current))
        updated = saved.copy()
        applied = set()
        for row in self.history["cooling"]:
            start, end = _cooling_start(row), row["time"]
            if start < since or end > cutoff + 1:
                continue
            # Consecutive windows can share an endpoint. Allow the same
            # sub-second Recorder timestamp skew as for heating cycles.
            overlaps = [
                i
                for i, old in enumerate(updated)
                if old["time"] > start + 1 and _cooling_start(old) < end - 1
            ]
            if not overlaps:
                updated.append(row)
            elif len(overlaps) == 1:
                i = overlaps[0]
                old = updated[i]
                if (
                    self.original_cooling.get(old["time"]) is not old
                    or abs(old["time"] - end) > 1
                    or abs(_cooling_start(old) - start) > 1
                    or (old.get("outdoor") is not None and row["outdoor"] is None)
                    or ("forecast_error" in old and "forecast_error" not in row)
                ):
                    continue
                updated[i] = row
            else:
                continue
            applied.add(end)

        updated.sort(key=lambda r: r["time"])
        updated = updated[-MAX_RECORDS:]
        if updated != saved:
            if saved:
                current.history["previous_cooling"] = [r.copy() for r in saved]
            current.history["cooling"] = updated
        return sum(row["time"] in applied for row in updated)

    def _apply_heating(self, current, since, upgrade):
        """Replace only unambiguous, fully covered cycles, never append duplicates."""
        rows = current.history["heating"]
        if not self.originals:
            # Explicit recovery of an empty room. Leave the live tail untouched.
            cutoff = rows[0]["started"] if rows else float("inf")
            if current.heating:
                cutoff = min(cutoff, current.heating.cycle)
            if self.active is not None:
                cutoff = min(cutoff, self.active)
            past = [
                row
                for start, end, row, from_idle in self.completed
                if from_idle and start > since and end < cutoff and row
            ]
            merged = (past + rows)[-MAX_RECORDS:]
            current.history["heating"] = merged
            return {"recalculated": len(merged) - len(rows), "maintenance": 0}

        updated = []
        recalculated = maintenance = 0
        for i, old in enumerate(rows):
            start = old["started"]
            if (
                start <= since
                or start == self.active
                or "durations" in old
                or self.originals.get(start) is not old
            ):
                updated.append(old)
                continue
            # Recorder and the live callback can timestamp the same event a
            # fraction of a second apart. Never join two separate cycles.
            stop = rows[i + 1]["started"] if i + 1 < len(rows) else float("inf")
            matches = [
                row
                for begin, end, row, _ in self.completed
                if abs(begin - start) <= 1
                and end < stop
                and -1 <= end - old["time"] <= MAX_GAP
            ]
            if len(matches) != 1:
                updated.append(old)
            elif matches[0] is None:
                maintenance += 1
            else:
                updated.append(matches[0])
                recalculated += 1
        if upgrade:
            # Recover missing independent runs in addition to enriching the
            # matched ones. Compare against original intervals, including live data.
            for start, end, row, from_idle in self.completed:
                if (
                    row
                    and from_idle
                    and start > since
                    and (self.active is None or end < self.active)
                    and all(
                        end < old["started"] - 1 or start > old["time"] + 1
                        for old in rows
                    )
                ):
                    updated.append(row)
                    recalculated += 1
            updated = sorted(updated, key=lambda r: r["started"])[-MAX_RECORDS:]
        if updated != rows:
            current.history["previous_heating"] = [row.copy() for row in rows]
            current.history["heating"] = updated
        return {"recalculated": recalculated, "maintenance": maintenance}


def _replay_day(hass, config, specs, models, states, start, end):
    """One bounded shared query per day, including attribute-only changes."""
    from homeassistant.components.recorder.history import get_significant_states

    watched = defaultdict(set)
    context = {config.get(OUTDOOR)} - {None, ""}
    for key, (room, source) in specs.items():
        for entity in (*learning_entities(room), source):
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
        self.recalculating = set()
        # Persist the scope until a successful replay, including across shutdowns.
        self.backfill = {}
        self.config = None

    async def start(self):
        try:
            stored = await self.store.async_load()
            if stored is not None and not isinstance(stored, dict):
                raise ValueError("Format de l’historique thermique inconnu")
        except Exception:
            # Never replace unreadable data with an empty model on shutdown.
            self.store.make_read_only()
            _LOGGER.exception(
                "Historique thermique illisible, sauvegarde suspendue jusqu’au rechargement"
            )
            stored = None
        else:
            stored = stored or {}
        self.reconfigure(stored)
        self.listeners = [
            async_dispatcher_connect(self.hass, DOMAIN, self.sync),
            async_track_time_interval(self.hass, self.tick, timedelta(minutes=5)),
            async_at_started(self.hass, self._seed),
        ]
        self.sync()

    @callback
    def _seed(self, hass):
        if self.backfill and (not self.replay or self.replay.done()):
            self._launch(self.backfill.copy())

    def recalculate(self, key):
        if key not in self.models:
            raise ValueError("Pièce inconnue")
        if self.replay and not self.replay.done():
            raise ValueError("Une relecture est déjà en cours.")
        task = self._launch({key: "recalculate"})
        if not task:
            raise ValueError("Historique Home Assistant indisponible.")
        return task

    def _launch(self, scopes):
        hass = self.hass
        registry = er.async_get(hass)
        specs = {}
        for key in scopes:
            source = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{device_key(self.manager.entry_id, key)}:source"
            )
            if source:
                specs[key] = (self.rooms[key], source)
        if not specs or DATA_INSTANCE not in hass.data:
            self.loading.difference_update(scopes)
            async_dispatcher_send(hass, SIGNAL)
            return
        self.recalculating = {k for k in specs if scopes[k] == "recalculate"}
        self.replay = hass.async_create_background_task(
            self._backfill(specs, self.models.copy(), self.config, scopes),
            "Climate Manager · historique thermique",
        )
        async_dispatcher_send(hass, SIGNAL)
        return self.replay

    async def _backfill(self, specs, originals, config, scopes):
        models = {
            k: _ThermalReplay(originals[k])
            if scopes[k] in ("recalculate", "upgrade")
            else RoomModel()
            for k in specs
        }
        states = {}
        results = {}
        try:
            end = dt_util.utcnow()
            since = (end - timedelta(days=HISTORY_DAYS)).timestamp()
            recorder = get_instance(self.hass)
            for days in range(HISTORY_DAYS, 0, -1):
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
                if current is not originals[key]:
                    continue
                if isinstance(model, _ThermalReplay):
                    results[key] = model.apply(
                        current, since, upgrade=scopes[key] == "upgrade"
                    )
                else:
                    current.prepend(model, heating_only=scopes[key] == "heating")
                if self.backfill.get(key) == scopes[key]:
                    self.backfill.pop(key)
        except Exception:
            _LOGGER.exception(
                "Historique thermique indisponible, poursuite en temps réel"
            )
        finally:
            self.loading.difference_update(scopes)
            self.recalculating.clear()
            self.changed()
        return results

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
                self.recalculating.discard(key)
                self.backfill.pop(key, None)
                saved = stored.get(key) if stored is not None else None
                if isinstance(saved, dict) and saved.get("identity") == _identity(room):
                    models[key] = RoomModel(saved.get("history"))
                    models[key].last_recalculation = _recalculation_summary(
                        saved.get("last_recalculation")
                    )
                    if saved.get("backfill") in (
                        "all",
                        "heating",
                        "recalculate",
                        "upgrade",
                    ):
                        self.backfill[key] = saved["backfill"]
                    elif saved.get("model_version") != 2:
                        self.backfill[key] = "upgrade"
                    comfort[key] = Comfort(saved.get("comfort"))
                else:
                    models[key] = RoomModel()
                    comfort[key] = Comfort()
                    if stored is not None and saved is None:
                        self.backfill[key] = "all"
                if self.backfill.get(key) in ("heating", "all", "upgrade"):
                    self.loading.add(key)
            # RoomTemperature also samples on expiry and identical reports.
            for entity in (room["climate"], *room["contacts"]):
                watched[entity].add(key)
        self.config, self.rooms, self.models = config, rooms, models
        self.comfort = comfort
        self.plans.clear()
        self.loading.intersection_update(rooms)
        self.recalculating.intersection_update(rooms)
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
                    reason = "Thermostat indisponible"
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

    def plan_start(self, room, stamp, due, target, limit):
        key = room["id"]

        def predict():
            reading, _ = _reading(
                room, self.manager.config, self.hass.states.get, stamp, target, True
            )
            if reading is None or key in self.loading:
                return None
            climate = self.hass.states.get(room["climate"])
            floor = _degrees(climate.attributes.get("temperature"))
            return self.models[key].predict(
                reading,
                remaining=(due - stamp) / MINUTE,
                floor=floor,
                correction=self.comfort[key].correction(target),
            )

        return self.comfort[key].plan(stamp, due, target, limit, predict)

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
    def sync(self, changed=None):
        if self.manager.config is not self.config:
            self.reconfigure()
            changed = None
        self.sample(
            self.rooms if changed is None else changed, dt_util.utcnow().timestamp()
        )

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
                refresh and (model.heating is not None or model.cooling)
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
                "model_version": 2,
                "comfort": self.comfort[key].data(),
                "backfill": self.backfill.get(key),
                "last_recalculation": model.last_recalculation,
                "history": {k: list(rows) for k, rows in model.history.items()},
            }
            for key, model in self.models.items()
        }

    def changed(self):
        self.store.async_delay_save(self.data, 30)
        async_dispatcher_send(self.hass, SIGNAL)

    def summary(self, room_id=None, *, compact=False, visible=None):
        result = {}
        for key, model in self.models.items():
            if visible is not None and key not in visible:
                continue
            if room_id is not None and room_id != key:
                continue
            data = model.summary(compact=compact)
            data["loading"] = key in self.loading
            if not compact:
                data["recalculating"] = key in self.recalculating
                data["preheat"] = (
                    {
                        **self.comfort[key].summary(),
                        "plan": self.plans.get(key),
                    }
                    if self.rooms[key].get("preheat")
                    or self.comfort[key].rows
                    or self.plans.get(key)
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
        self.recalculating.discard(key)
        self.backfill.pop(key, None)
        if (
            self.rooms[key].get("preheat")
            or self.rooms[key].get("prestop")
            or self.manager.ctrl.planners[key].vacation
        ):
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
