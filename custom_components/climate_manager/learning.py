"""Passive thermal observations and read-only estimates for the planner."""

import asyncio
import logging
from collections import defaultdict, deque
from datetime import timedelta
from heapq import merge
from math import expm1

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
from .const import DOMAIN, OUTDOOR, SOLAR, device_key
from .measurements import degrees as _degrees
from .measurements import measure, probes
from .physics import ComfortEstimate
from .preheat import Comfort
from .solar import MAX_AGE, MAX_WATTS
from .thermal import (
    HOUR,
    MATCH_TOLERANCE,
    MAX_GAP,
    MAX_RECORDS,
    MINUTE,
    Reading,
    Rest,
    RoomModel,
)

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


def _watts(state):
    if not state or state.attributes.get("unit_of_measurement") != "W/m²":
        return None
    try:
        watts = number(state.state)
    except ValueError:
        return None
    return watts if 0 <= watts <= MAX_WATTS else None


def _irradiance(get, entity, stamp, live):
    state = get(entity) if entity else None
    if state:
        updated = state.last_reported if live else state.last_updated
        if 0 <= stamp - updated.timestamp() <= MAX_AGE:
            return _watts(state)
    return None


def _sample_light(models, state, stamp):
    watts = _watts(state)
    for model in models.values():
        if model.rest:
            model.rest.sample_light(stamp, watts)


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
        _irradiance(get, config.get(SOLAR), stamp, live),
    ), None


SKIP_REASONS = ("boundary", "live", "overlap", "richer", "capacity")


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
    result = {key: saved[key] for key in limits}
    for key in ("heating_skipped", "cooling_skipped"):
        counts = saved.get(key)
        if isinstance(counts, dict):
            result[key] = {
                k: v
                for k, v in counts.items()
                if k in SKIP_REASONS and type(v) is int and 0 < v <= MAX_RECORDS
            }
    return result


def _cooling_start(row):
    return row["time"] - row.get("hours", 1) * HOUR


def _cooling_cutoff(model):
    if model.rest and model.rest.baseline:
        return model.rest.baseline.observed
    return float("inf")


def _replacement(old, row):
    """Do not downgrade context or re-grade an unchanged measurement."""
    keys = ("net_error", "forecast_error")
    if any(old.get(k) is not None and row.get(k) is None for k in ("outdoor", *keys)):
        return None
    if all(
        old.get(k) == row.get(k)
        for k in ("air", "outdoor", "gain", "minutes", "rate", "hours")
    ):
        updated = row.copy()
        for key in keys:
            if key not in old:
                continue
            bias = key.replace("_error", "_bias")
            if old[key] != row.get(key):
                updated.pop(bias, None)
            updated[key] = old[key]
            if bias in old:
                updated[bias] = old[bias]
        return updated
    return row


def _overlap(first, second):
    # Shared endpoints and sub-second timestamp differences are harmless.
    return (
        first["time"] > _cooling_start(second) + 1
        and second["time"] > _cooling_start(first) + 1
    )


class _SolarReplay(RoomModel):
    """Only idle windows are needed when enabling a solar sensor."""

    def observe(self, point):
        if point.heating is not False:
            return self.interrupt()
        if not self.previous or not point.follows(self.previous):
            self.rest = Rest(point, None)
        self.previous = point
        return self._observe_rest(point)


class _ThermalReplay(RoomModel):
    """Run the same model in isolation. Only a confirmed stop closes a cycle."""

    def __init__(self, current):
        super().__init__(location=current.location)
        self.completed = deque(maxlen=MAX_RECORDS)
        # A live window replaces its row. Never overwrite one that changed
        # during the query, even if it ended before Recorder caught up.
        rows = current.history["heating"]
        self.originals = {row["started"]: row for row in rows}
        self.original_peaks = list(current.history["peaks"])
        self.original_solar = list(current.history.get("solar", ()))
        self.original_cooling = {r["time"]: r for r in current.history["cooling"]}
        self.cooling_cutoff = _cooling_cutoff(current)
        self.active = current.heating.cycle if current.heating else None
        if rows and "durations" in rows[-1]:
            self.active = rows[-1]["started"]
        self.from_idle = False
        self.first = None
        self.skipped = {"heating": defaultdict(int), "cooling": defaultdict(int)}

    def observe(self, point):
        if self.first is None:
            # Warm-start only from observations completed before the first
            # usable Recorder sample. Never let a cycle predict itself.
            self.first = min(point.time, point.observed) - MATCH_TOLERANCE
            self.history["heating"] = [
                r
                for r in self.originals.values()
                if r["time"] < self.first
                and "durations" not in r
                and r["started"] != self.active
            ]
            self.history["peaks"] = [
                p for p in self.original_peaks if p["time"] < self.first
            ]
            self.history["cooling"] = [
                r for r in self.original_cooling.values() if r["time"] < self.first
            ]
            if self.original_solar:
                self.history["solar"] = [
                    r for r in self.original_solar if r["time"] < self.first
                ]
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
        if self.first is not None:
            # Seed data is context only, never a recovered window.
            self.history["cooling"] = [
                r for r in self.history["cooling"] if r["time"] >= self.first
            ]
        result = self._apply_heating(current, since)
        current.merge_checks(self)
        current.merge_solar(self)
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
            self._apply_peaks(current, since)
            result["cooling_recalculated"] = self._apply_cooling(current, since)
            current.last_recalculation = {
                **result,
                "time": int(dt_util.utcnow().timestamp()),
                "heating_found": len(self.completed),
                "cooling_found": len(self.history["cooling"]),
                "heating_skipped": dict(self.skipped["heating"]),
                "cooling_skipped": dict(self.skipped["cooling"]),
            }
        return result

    def _apply_peaks(self, current, since):
        """Recover only completed, timed peaks. Preserve live observations."""
        peaks = current.history["peaks"].copy()
        cutoff = (
            current.rest.start.time
            if current.rest and not current.rest.baseline
            else float("inf")
        )
        for peak in self.history["peaks"]:
            if not peak.get("heating_minutes") or not since < peak["time"] < cutoff:
                continue
            matches = [
                i
                for i, old in enumerate(peaks)
                if abs(old["time"] - peak["time"]) <= MATCH_TOLERANCE
            ]
            if not matches:
                peaks.append(peak)
            elif len(matches) == 1:
                i = matches[0]
                old = peaks[i]
                if "heating_minutes" not in old and (old["gain"], old["lag"]) == (
                    peak["gain"],
                    peak["lag"],
                ):
                    peaks[i] = {**old, "heating_minutes": peak["heating_minutes"]}
        current.history["peaks"] = sorted(peaks, key=lambda p: p["time"])[-MAX_RECORDS:]

    def _apply_cooling(self, current, since):
        """Replace shifted neighbours together, keeping live/partial windows intact."""
        saved = current.history["cooling"]
        cutoff = min(self.cooling_cutoff, _cooling_cutoff(current))
        skipped = self.skipped["cooling"]
        replacements = {}
        extra = []
        for row in self.history["cooling"]:
            start, end = _cooling_start(row), row["time"]
            if start < since or end > cutoff + 1:
                skipped["boundary"] += 1
                continue
            matches = [
                i
                for i, old in enumerate(saved)
                if abs(_cooling_start(old) - start) <= MATCH_TOLERANCE
                and abs(old["time"] - end) <= MATCH_TOLERANCE
            ]
            if not matches:
                extra.append(row)
                continue
            if len(matches) != 1 or matches[0] in replacements:
                skipped["overlap"] += 1
                continue
            i = matches[0]
            old = saved[i]
            if self.original_cooling.get(old["time"]) is not old:
                skipped["live"] += 1
            elif replacement := _replacement(old, row):
                replacements[i] = replacement
            else:
                skipped["richer"] += 1

        # A retained neighbour can invalidate a whole chain of shifted
        # windows. Recorder windows are disjoint from each other by construction.
        retained = [old for i, old in enumerate(saved) if i not in replacements]
        while retained and replacements:
            conflicts = [
                i
                for i, row in replacements.items()
                if any(_overlap(row, old) for old in retained)
            ]
            retained = [saved[i] for i in conflicts]
            for i in conflicts:
                del replacements[i]
                skipped["overlap"] += 1
        updated = [replacements.get(i, old) for i, old in enumerate(saved)]
        # A neighbour moving in this same pass can free a missing interval.
        # Check gaps against the final boundaries, not the original ones.
        applied = list(replacements.values())
        for row in extra:
            if any(_overlap(row, old) for old in updated):
                skipped["overlap"] += 1
            else:
                updated.append(row)
                applied.append(row)
        return self._commit(current, "cooling", updated, applied)

    def _apply_heating(self, current, since):
        """Match independent completed runs, or fill a fully observed gap."""
        saved = current.history["heating"]
        skipped = self.skipped["heating"]
        updated = saved.copy()
        applied = []
        maintenance = 0
        cutoff = min(
            self.active if self.active is not None else float("inf"),
            current.heating.cycle if current.heating else float("inf"),
        )
        for begin, end, row, from_idle in self.completed:
            if begin <= since or end >= cutoff:
                skipped["boundary"] += 1
                continue
            overlaps = [
                i
                for i, old in enumerate(saved)
                if begin < old["time"] and end >= old["started"]
            ]
            if (
                not overlaps
                and from_idle
                and row
                and all(abs(begin - old["started"]) > MATCH_TOLERANCE for old in saved)
            ):
                updated.append(row)
                applied.append(row)
                continue
            if len(overlaps) != 1:
                skipped["overlap"] += 1
                continue
            i = overlaps[0]
            old = saved[i]
            start = old["started"]
            if start <= since:
                skipped["boundary"] += 1
            elif "durations" in old or self.originals.get(start) is not old:
                skipped["live"] += 1
            elif (
                updated[i] is not old
                or abs(begin - start) > MATCH_TOLERANCE
                or not -MATCH_TOLERANCE <= end - old["time"] <= MAX_GAP
            ):
                skipped["overlap"] += 1
            elif row is None and "net_error" not in old and "forecast_error" not in old:
                updated[i] = None
                maintenance += 1
            elif row and (replacement := _replacement(old, row)):
                updated[i] = replacement
                applied.append(replacement)
            else:
                skipped["richer"] += 1
        count = self._commit(current, "heating", [r for r in updated if r], applied)
        return {"recalculated": count, "maintenance": maintenance}

    def _commit(self, current, series, rows, applied):
        saved = current.history[series]
        updated = sorted(rows, key=lambda row: row["time"])[-MAX_RECORDS:]
        if updated != saved:
            if saved:
                current.history["previous_" + series] = [r.copy() for r in saved]
            current.history[series] = updated
        kept = {id(row) for row in updated}
        count = sum(id(row) in kept for row in applied)
        if count < len(applied):
            self.skipped[series]["capacity"] += len(applied) - count
        return count


def _replay_day(hass, config, specs, models, states, start, end):
    """One bounded shared query per day, including attribute-only changes."""
    from homeassistant.components.recorder.history import get_significant_states

    watched = defaultdict(set)
    context = {config.get(OUTDOOR), config.get(SOLAR)} - {None, ""}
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
        if state.entity_id == config.get(SOLAR):
            _sample_light(models, state, state.last_updated.timestamp())
        for key in watched.get(state.entity_id, ()):
            if key not in models:
                continue
            room, source = specs[key]
            decision = states.get(source)
            if (
                not decision
                or decision.state in (*MISSING, "disabled", "manual")
                or decision.attributes.get("room_id") != key
            ):
                models[key].interrupt()
                continue
            try:
                _observe(
                    models[key],
                    room,
                    config,
                    states.get,
                    state.last_updated.timestamp(),
                    decision.attributes,
                )
            except Exception:
                _LOGGER.exception("Relecture impossible pour la pièce %s", key)
                models.pop(key)


def _live_state(model):
    if model.pause_reason:
        return model.pause_reason
    point = model.previous
    return (
        (
            point.air,
            point.target,
            point.outdoor,
            point.irradiance,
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
        self.outdoor_mean = None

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
    def _seed(self, _):
        if self.backfill and (not self.replay or self.replay.done()):
            self._launch(self.backfill.copy())

    def recalculate(self, key=None):
        if key is not None and key not in self.models:
            raise ValueError("Pièce inconnue")
        if self.replay and not self.replay.done():
            raise ValueError("Une relecture est déjà en cours.")
        rooms = self.models if key is None else (key,)
        task = self._launch(dict.fromkeys(rooms, "recalculate"))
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
        models = {}
        for key in specs:
            current = originals[key]
            if scopes[key] in ("recalculate", "upgrade"):
                models[key] = _ThermalReplay(current)
            elif scopes[key] == "solar":
                models[key] = _SolarReplay(location=current.location)
            else:
                models[key] = RoomModel(location=current.location)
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
                if self.config.get(SOLAR) != config.get(SOLAR):
                    # A queued replay will use the new sensor for every day.
                    return results
            for key, model in models.items():
                current = self.models.get(key)
                if current is not originals[key]:
                    continue
                if scopes[key] == "solar":
                    current.merge_solar(model, include_nights=True)
                elif isinstance(model, _ThermalReplay):
                    # apply replaces whole series. Keep the original lists in
                    # case one room fails between heating and cooling.
                    before = current.history.copy()
                    try:
                        results[key] = model.apply(
                            current, since, upgrade=scopes[key] == "upgrade"
                        )
                    except Exception:
                        current.history.clear()
                        current.history.update(before)
                        _LOGGER.exception("Recalcul impossible pour la pièce %s", key)
                        continue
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
        sensor = config.get(SOLAR)
        changed_sensor = self.config is not None and sensor != self.config.get(SOLAR)
        location = (
            (self.hass.config.latitude, self.hass.config.longitude) if sensor else None
        )
        for key, room in rooms.items():
            previous = self.rooms.get(key)
            old_sensor = self.config.get(SOLAR) if self.config else None
            if previous and _identity(room) == _identity(previous):
                models[key] = self.models[key]
                comfort[key] = self.comfort[key]
            else:
                self.loading.discard(key)
                self.recalculating.discard(key)
                self.backfill.pop(key, None)
                saved = stored.get(key) if stored is not None else None
                if isinstance(saved, dict) and saved.get("identity") == _identity(room):
                    old_sensor = saved.get(SOLAR)
                    models[key] = RoomModel(saved.get("history"))
                    models[key].last_recalculation = _recalculation_summary(
                        saved.get("last_recalculation")
                    )
                    if saved.get("backfill") in (
                        "all",
                        "heating",
                        "recalculate",
                        "upgrade",
                        "solar",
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
            model = models[key]
            model.location = location
            if old_sensor != sensor:
                model.history.pop("solar", None)
                if model.rest:
                    model.rest.energy = None
                if sensor:
                    self.backfill.setdefault(key, "solar")
                elif self.backfill.get(key) == "solar":
                    del self.backfill[key]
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
            if sensor:
                watched[sensor] = set()

            @callback
            def change(event):
                entity = event.data["entity_id"]
                state = event.data["new_state"]
                keys = watched[entity]
                if entity == sensor:
                    _sample_light(self.models, state, event.time_fired_timestamp)
                    return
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
            if self.backfill and (changed_sensor or "solar" in self.backfill.values()):
                # A save can arrive while a different sensor is still replaying.
                if self.replay and not self.replay.done():
                    self.replay.add_done_callback(self._seed)
                else:
                    self.hass.loop.call_soon(self._seed, self.hass)

    def _comfort_outdoor(self, stamp):
        """Share one two-hour exponential average across all rooms."""
        entity = self.manager.config.get(OUTDOOR)
        state = self.hass.states.get(entity) if entity else None
        value = (
            _degrees(state.state, state.attributes.get("unit_of_measurement"))
            if state
            else None
        )
        if value is None or not 0 <= stamp - state.last_reported.timestamp() <= HOUR:
            self.outdoor_mean = None
            return None
        if self.outdoor_mean:
            sensor, at, mean = self.outdoor_mean
            if sensor == entity and 0 <= stamp - at <= HOUR:
                value = mean + (value - mean) * -expm1(-(stamp - at) / (2 * HOUR))
        self.outdoor_mean = entity, stamp, value
        return value

    def comfort_estimate(self, room, stamp, base):
        key = room["id"]
        if key in self.loading:
            return ComfortEstimate(cold_status="loading", solar_status="loading")
        watts = _irradiance(
            self.hass.states.get, self.manager.config.get(SOLAR), stamp, True
        )
        return self.models[key].comfort_estimate(
            stamp, base, self._comfort_outdoor(stamp), watts
        )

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
        if self.outdoor_mean:
            self._comfort_outdoor(now.timestamp())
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
                SOLAR: self.config.get(SOLAR),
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
            data["recalculating"] = key in self.recalculating
            if not compact:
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
        self.models[key] = RoomModel(location=self.models[key].location)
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
            self.replay.remove_done_callback(self._seed)
            self.replay.cancel()
            await asyncio.gather(self.replay, return_exceptions=True)
        await self.store.async_save(self.data())
