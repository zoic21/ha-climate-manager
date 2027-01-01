"""Room temperature and optional external inputs, independent of setpoint control."""

import asyncio
import logging
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from statistics import fmean

from homeassistant.const import EVENT_STATE_REPORTED
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util

from .conditions import MISSING, number
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)
SINGLE_SENSORS = {"temperature_sensor", "humidity_sensor"}
MEASUREMENT_FIELDS = SINGLE_SENSORS | {
    "temperature_sensors",
    "temperature_max_age",
    "send_temperature",
    "temperature_outputs",
}
DEFAULT_AGE = 60  # Minutes since HA last received a report, even an identical one.
REMINDER = 30 * 60
RETRY = 60


def probes(room):
    """Keep single-probe configurations and their learning identity intact."""
    if sensor := room.get("temperature_sensor"):
        return [sensor]
    return room.get("temperature_sensors", [])


def degrees(value, unit=None):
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


@dataclass(slots=True)
class Measurement:
    value: float | None
    excluded: dict[str, str]
    reported: float | None
    expires: float | None


def measure(room, get, stamp, *, live=True):
    """Use the same inputs for the room, live predictions and Recorder replay."""
    age = room.get("temperature_max_age", DEFAULT_AGE) * 60
    values, reports, excluded = [], [], {}
    for entity in probes(room):
        state = get(entity)
        if not state or state.state in MISSING or state.attributes.get("restored"):
            excluded[entity] = (
                "Inconnue" if state and state.state == "unknown" else "Indisponible"
            )
            continue
        value = degrees(state.state, state.attributes.get("unit_of_measurement"))
        if (
            value is None
            or "ambient_room" in state.attributes
            or state.attributes.get("device_class") not in (None, "temperature")
        ):
            excluded[entity] = "Mesure ou unité invalide"
            continue
        reported = (state.last_reported if live else state.last_updated).timestamp()
        if reported + age <= stamp:
            excluded[entity] = "Mesure trop ancienne"
            continue
        reports.append(reported)
        values.append(value)
    if not values:
        return Measurement(None, excluded, None, None)
    return Measurement(
        round(fmean(values), 6), excluded, max(reports), min(reports) + age
    )


def valve_value(state, temperature):
    """Quantize on the number entity's grid. Never clamp to a substitute value."""
    if not state or state.state == "unavailable" or state.attributes.get("restored"):
        raise ValueError("Vanne indisponible")
    attrs = state.attributes
    if attrs.get("unit_of_measurement") not in (None, "°C") or attrs.get(
        "device_class"
    ) not in (None, "temperature"):
        raise ValueError("Entrée de température en °C attendue")
    try:
        step = Decimal(str(number(attrs["step"])))
        low = Decimal(str(number(attrs.get("min", 0))))
        high = Decimal(str(number(attrs.get("max", 100))))
        value = Decimal(str(temperature))
        if step <= 0 or low > high:
            raise ValueError
        index = ((value - low) / step).to_integral_value(rounding=ROUND_HALF_UP)
        result = low + index * step
    except (ValueError, KeyError, InvalidOperation) as exc:
        raise ValueError("Pas ou limites invalides") from exc
    if not low <= value <= high or not low <= result <= high:
        raise ValueError("Température hors plage")
    return float(result)


def check_external(hass, room):
    """A managed profile is a number too. Never write back into our own entities."""
    registry = er.async_get(hass)
    for entity in (*probes(room), *room.get("temperature_outputs", [])):
        if (entry := registry.async_get(entity)) and entry.platform == DOMAIN:
            raise ValueError(
                "Choisissez des sondes et vannes externes à Climate Manager."
            )


def listen(hass, rooms):
    """Filter the high-frequency state_reported bus once for the whole entry."""
    watched = defaultdict(list)
    for room in rooms:
        for entity in (*room.inputs, *room.outputs):
            watched[entity].append(room)

    @callback
    def relevant(data):
        return data["entity_id"] in watched and data["entity_id"].startswith("sensor.")

    @callback
    def update(event):
        for room in watched[event.data["entity_id"]]:
            room.refresh()

    @callback
    def started(hass):
        for room in rooms:
            room.ready = True
            room.refresh()

    return [
        async_track_state_change_event(hass, watched, update),
        hass.bus.async_listen(EVENT_STATE_REPORTED, update, event_filter=relevant),
        async_at_started(hass, started),
    ]


class RoomTemperature:
    """One expiry timer per room and at most one concurrent call per valve."""

    def __init__(self, manager, room, previous=None):
        self.manager = manager
        self.hass = manager.hass
        self.room = room
        self.key = room["id"]
        self.inputs = set(probes(room))
        self.outputs = (
            room.get("temperature_outputs", []) if room.get("send_temperature") else []
        )
        self.reading = Measurement(None, {}, None, None)
        self.errors = {}
        self.sent = {}
        self.pending = {}
        self.timer = None
        # Unrelated edits must not cause another radio write or delay the reminder.
        if previous and self.inputs == previous.inputs:
            for entity in self.outputs:
                if entity in previous.sent and entity not in previous.pending:
                    self.sent[entity] = previous.sent[entity]
                    if entity in previous.errors:
                        self.errors[entity] = previous.errors[entity]
        self.ready = False
        self._published = None

    async def stop(self):
        self.ready = False
        if self.timer:
            self.timer()
        for entity, task in self.pending.items():
            self.sent.pop(entity, None)
            task.cancel()
        if self.pending:
            await asyncio.gather(*self.pending.values(), return_exceptions=True)

    @callback
    def refresh(self, _now=None):
        if self.timer:
            self.timer()
            self.timer = None
        now = dt_util.utcnow().timestamp()
        previous = self.reading
        self.reading = reading = measure(self.room, self.hass.states.get, now)
        deadlines = [reading.expires] if reading.expires else []
        if reading.value is None or not self.ready or not self.manager.ctrl.enabled:
            self.sent.clear()
            self.errors.clear()
        else:
            for entity in self.outputs:
                try:
                    entry = er.async_get(self.hass).async_get(entity)
                    if entry and entry.platform == DOMAIN:
                        raise ValueError("Entrée Climate Manager interdite")
                    value = valve_value(self.hass.states.get(entity), reading.value)
                except ValueError as exc:
                    self.sent.pop(entity, None)
                    self.errors[entity] = str(exc)
                    continue
                if entity in self.pending:
                    continue
                last, due = self.sent.get(entity, (None, 0))
                if last == value and now < due:
                    deadlines.append(due)
                    continue
                self.sent[entity] = (value, now + REMINDER)
                self.pending[entity] = self.hass.async_create_task(
                    self._send(entity, value, reading), eager_start=False
                )
        if deadlines:
            self.timer = async_track_point_in_utc_time(
                self.hass, self.refresh, datetime.fromtimestamp(min(deadlines), UTC)
            )
        snapshot = reading.value, reading.excluded, self.errors.copy()
        if self._published != snapshot:
            self._published = snapshot
            async_dispatcher_send(self.hass, f"{DOMAIN}_measurement_{self.key}")
        if previous != reading and self.manager.active:
            if self.manager.ctrl.learning:
                self.manager.ctrl.learning.sample([self.key], now)
            self.manager.ctrl.ambient_changed(self.key)

    async def _send(self, entity, value, reading):
        try:
            # A second event may have invalidated this sample before dispatch.
            if (
                not self.ready
                or not self.manager.active
                or not self.manager.ctrl.enabled
                or entity not in self.sent
                or self.reading.value != reading.value
                or dt_util.utcnow().timestamp() >= reading.expires
            ):
                self.sent.pop(entity, None)
                return
            async with asyncio.timeout(30):
                await self.hass.services.async_call(
                    "number",
                    "set_value",
                    {"entity_id": entity, "value": value},
                    blocking=True,
                )
            if entity in self.sent:
                self.errors.pop(entity, None)
        except Exception:
            _LOGGER.warning(
                "External temperature update failed for %s", entity, exc_info=True
            )
            if entity in self.sent:
                self.errors[entity] = "Échec de transmission"
                self.sent[entity] = (value, dt_util.utcnow().timestamp() + RETRY)
        finally:
            self.pending.pop(entity, None)
            if self.ready and self.manager.active:
                self.refresh()
