"""One event-driven controller per HA entry, with a durable command journal."""

import asyncio
import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from functools import partial
from math import isclose

from homeassistant.components.climate import ClimateEntityFeature
from homeassistant.const import EVENT_CALL_SERVICE, UnitOfTemperature
from homeassistant.core import CoreState, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.util import dt as dt_util
from homeassistant.util.hass_dict import HassKey

from .conditions import number
from .const import DOMAIN
from .engine import CHECKS, CONTACT_WAIT, MISSING, Planner, control
from .strategy import Command, Decision, setpoint

_LOGGER = logging.getLogger(__name__)
_STARTUP_UNTIL = HassKey[datetime](f"{DOMAIN}_startup_until")
STARTUP_DELAY = timedelta(seconds=60)
# Publish partial results if another room's journal write is slow.
MAX_BATCH_WAIT = 0.05
MODE_WAIT = "En attente de stabilisation"
DEVICE_FIELDS = (
    "hvac_modes",
    "supported_features",
    "min_temp",
    "max_temp",
    "target_temp_step",
    "temperature",
)
USER_ACTIONS = {"set_temperature", "set_hvac_mode", "turn_on", "turn_off", "toggle"}


def _check_device(hass, device, strategy, actual, command):
    """Return a reason for holding the command instead of silently rounding a target."""
    if actual is None:
        return "Thermostat ou consigne indisponible"
    if device.state not in (strategy.mode, "off"):
        return "Mode du thermostat incompatible"
    if hass.config.units.temperature_unit != UnitOfTemperature.CELSIUS:
        return "Configurer Home Assistant en degrés Celsius"
    attrs = device.attributes
    modes = attrs.get("hvac_modes") or []
    if (
        not isinstance(modes, (list, tuple, set))
        or strategy.mode not in modes
        or command["hvac_mode"] not in modes
    ):
        return "Mode demandé non pris en charge"
    if command["hvac_mode"] == "off":
        return None
    target = command["temperature"]
    features = attrs.get("supported_features")
    if (
        not isinstance(features, int)
        or not features & ClimateEntityFeature.TARGET_TEMPERATURE
    ):
        return "Consigne simple non prise en charge"
    try:
        low = number(attrs.get("min_temp", 0))
        high = number(attrs.get("max_temp", 100))
        if not low <= target <= high:
            return "Consigne hors limites du thermostat"
        if attrs.get("target_temp_step") is not None:
            step = number(attrs["target_temp_step"])
            if step <= 0 or not isclose(
                (target - low) / step, round((target - low) / step), abs_tol=1e-6
            ):
                return "Pas de consigne incompatible"
    except ValueError, OverflowError:
        return "Caractéristiques du thermostat invalides"
    return None


class Controller:
    """Coalesce concurrent inputs and serialize state transitions before dispatch."""

    def __init__(self, hass, config, memory, save, notify):
        self.hass = hass
        self.config = config
        self.memory = memory
        self.save = save
        self.notify = notify
        self.enabled = True
        self.forced = {}
        self.status = {}
        self.planners = {r["id"]: Planner(config, r) for r in config["rooms"]}
        self._watched = defaultdict(set)
        self._timers = {}
        self._listeners = []
        self.lock = asyncio.Lock()
        self._active = False
        self._queued = set()
        self._changed = False
        self._batch_timer = None
        self._slots = {}
        self._mode_at = {}
        self._ready_at = {}
        self._override = {}
        self._blocked = set()
        self.startup_until = None

    def inherit_holds(self, previous, kept):
        """Keep pending holds while replacing listeners after a panel edit."""
        for key in kept:
            if key in previous._ready_at:
                self._ready_at[key] = previous._ready_at[key]
            if (
                self.config["mode_entity"] == previous.config["mode_entity"]
                and key in previous._mode_at
            ):
                self._mode_at[key] = previous._mode_at[key]
            if key in previous._override:
                self._override[key] = previous._override[key]

    async def async_prepare(self):
        """Validate and bind the new conditions before retiring a working controller."""
        try:
            for key, planner in self.planners.items():
                await planner.prepare(self.hass)
                await planner.conditions.listen(self.hass, partial(self._queue, key))
                for entity in planner.entities:
                    self._watched[entity].add(key)
        except BaseException:
            await self.async_stop()
            raise

    async def async_start(self):
        """Listen before reading any state, so changes during disk writes are seen."""
        if not self._watched:
            await self.async_prepare()
        self._blocked = {
            key for key, state in self.memory.items() if state.get("blocked")
        }
        self._active = True
        self._listeners = [
            async_track_state_change_event(self.hass, self._watched, self._change),
            self.hass.bus.async_listen(EVENT_CALL_SERVICE, self._service),
        ]
        if self.hass.state is not CoreState.running or _STARTUP_UNTIL in self.hass.data:
            # Zero means HA has not finished starting. Edits and reloads share
            # the original deadline, even when they replace this controller.
            self.startup_until = 0
            self._listeners.append(async_at_started(self.hass, self._start_grace))
        for key in self.planners:
            await self._refresh(key)

    @callback
    def _start_grace(self, hass):
        now = dt_util.utcnow()
        until = hass.data.setdefault(_STARTUP_UNTIL, now + STARTUP_DELAY)
        if until <= now:
            hass.data.pop(_STARTUP_UNTIL)
            self.startup_until = None
            return
        self.startup_until = until.timestamp()
        self._listeners.append(
            async_track_point_in_utc_time(hass, self._finish_grace, until)
        )
        self.notify()

    @callback
    def _finish_grace(self, _now):
        self.hass.data.pop(_STARTUP_UNTIL, None)
        self.startup_until = None
        # Publish the end of the hold even if every valve is already on target.
        self._changed = True
        for key in self.planners:
            self._queue(key)
        if not self.planners:
            self._flush_batch()

    async def async_stop(self):
        """Drain in-progress journal writes, disallowing all further sends."""
        self._active = False
        self._changed = False
        if self._batch_timer is not None:
            self._batch_timer.cancel()
            self._batch_timer = None
        for planner in self.planners.values():
            planner.conditions.close()
        for cancel in self._listeners:
            cancel()
        for _, cancel in self._timers.values():
            cancel()
        self._listeners.clear()
        self._timers.clear()
        async with self.lock:
            self._queued.clear()

    async def async_mode(self, room_id, manual):
        if (
            not self._active
            or room_id not in self.planners
            or not isinstance(manual, bool)
        ):
            raise ValueError("Pièce ou mode invalide")
        if not manual:
            self._blocked.discard(room_id)
        self._override[room_id] = manual
        await self._refresh(room_id)

    def manual_command(self, key, temperature, auto_target=None):
        """Check the current room and valve again before a manual adjustment."""
        if not self._active or not self.enabled or key in self._blocked:
            raise ValueError("Réglage indisponible pendant la suspension du pilotage")
        if auto_target is None:
            if not self.memory.get(key, {}).get("manual"):
                raise ValueError("La pièce n’est plus en mode Manuel")
        elif self.status[key]["target"] != number(auto_target):
            raise ValueError("La consigne automatique a changé")
        elif temperature == auto_target:
            raise ValueError("La consigne automatique est inchangée")
        planner = self.planners[key]
        strategy = planner.strategy
        climate = planner.room["climate"]
        device = self.hass.states.get(climate)
        if not device or device.state != strategy.mode:
            raise ValueError("Le thermostat doit être en mode chauffage")
        command = strategy.command(number(temperature))
        if strategy.is_resume(command):
            raise ValueError("5 °C est réservé à la reprise automatique")
        if error := _check_device(
            self.hass, device, strategy, strategy.reported(device), command
        ):
            raise ValueError(error)
        # A manual adjustment must never switch HVAC mode or turn on the valve.
        return {"entity_id": climate, "temperature": command["temperature"]}

    async def async_recalculate(self, room_id=None):
        """Re-evaluate without clearing holds or restarting pending retries."""
        for key in self.planners if room_id is None else (room_id,):
            await self._refresh(key)

    async def async_enable(self, enabled):
        """Cancel pending orders on pause. Keep individual manual holds."""
        async with self.lock:
            if self.enabled == enabled:
                return
            previous = self.memory.copy()
            self.enabled = enabled
            for key, record in previous.items():
                if not record.get("manual"):
                    self.memory[key] = {}
            try:
                await self.save()
            except BaseException:
                self.enabled = not enabled
                self.memory.update(previous)
                raise
        await self.async_recalculate()
        self.notify()

    async def async_force(self, key, profile):
        async with self.lock:
            if (
                profile is not None
                and profile not in self.planners[key].room["profiles"]
            ):
                raise ValueError("Profil inconnu")
            previous = self.forced.copy()
            if profile is None:
                self.forced.pop(key, None)
            else:
                self.forced[key] = profile
            if previous == self.forced:
                return
            try:
                await self.save()
            except BaseException:
                self.forced = previous
                raise
        await self._refresh(key)

    @callback
    def _queue(self, key):
        if self._active and key not in self._queued:
            self._queued.add(key)
            self.hass.async_create_task(self._refresh(key), eager_start=False)

    @callback
    def _change(self, event):
        e = event.data["entity_id"]
        old, new = event.data["old_state"], event.data["new_state"]
        before = old.state if old else None
        after = new.state if new else None
        for key in self._watched[e]:
            planner = self.planners[key]
            if (
                before != after
                and before in ("on", "off")
                and e in planner.room["contacts"]
            ):
                # The first valid state may have changed again before the queued
                # refresh, or while another confirmed opening took priority.
                planner.initial_closed[e] = None
            if e == planner.mode and before != after:
                if before not in MISSING and after not in MISSING:
                    self._mode_at[key] = new.last_changed.timestamp() + 60
                else:
                    self._mode_at.pop(key, None)
            if e == planner.room["climate"]:
                # Ignore ambient readings unless a condition explicitly watches the device.
                if (
                    before == after
                    and old
                    and new
                    and e not in planner.conditions.entities
                    and all(
                        old.attributes.get(a) == new.attributes.get(a)
                        for a in DEVICE_FIELDS
                    )
                ):
                    continue
                if before in MISSING and after not in MISSING and old:
                    self._ready_at[key] = new.last_changed.timestamp() + 30
                strategy = planner.strategy
                reported = strategy.reported(new)
                if self.enabled and (
                    before != after or reported != strategy.reported(old)
                ):
                    if strategy.is_resume(reported):
                        self._override[key] = False
                    elif new and new.context.user_id and after not in MISSING:
                        self._override[key] = True
            self._queue(key)

    @callback
    def _service(self, event):
        data = event.data
        if (
            not self.enabled
            or not event.context.user_id
            or data.get("domain") != "climate"
            or data.get("service") not in USER_ACTIONS
        ):
            return
        args = data.get("service_data", {})
        targets = args.get("entity_id") or []
        if isinstance(targets, str):
            targets = [part.strip() for part in targets.split(",")]
        for key, planner in self.planners.items():
            if planner.room["climate"] in targets or "all" in targets:
                if data["service"] == "set_temperature" and planner.strategy.is_resume(
                    args
                ):
                    continue  # Resume only once the device reports the requested state.
                self._override[key] = True
                self._queue(key)

    def _arm(self, key, deadline):
        @callback
        def wake(_):
            self._timers.pop(key, None)
            self._queue(key)

        if key in self._timers:
            current, cancel = self._timers[key]
            if current == deadline:
                return
            cancel()
        timer = async_track_point_in_utc_time(
            self.hass, wake, datetime.fromtimestamp(deadline, UTC)
        )
        self._timers[key] = deadline, timer

    async def _refresh(self, key):
        async with self.lock:
            self._queued.discard(key)
            if not self._active:
                return
            now = dt_util.now()
            stamp = now.timestamp()
            planner = self.planners[key]
            state = self.hass.states.get
            strategy = planner.strategy
            status, slot, deadline = planner.evaluate(now, state, self.forced.get(key))
            climate = planner.room["climate"]
            device = state(climate)
            actual = strategy.reported(device)
            status["actual"] = setpoint(actual)

            # Only real schedule transitions and stable mode changes lift a hold.
            resume = self._slots.get(key, slot) != slot or (
                key not in self._slots and strategy.is_resume(actual)
            )
            self._slots[key] = slot
            for times in (self._mode_at, self._ready_at):
                if key not in times:
                    continue
                if stamp >= times[key]:
                    times.pop(key)
                    if times is self._mode_at:
                        resume = True
                else:
                    deadline = min(deadline, times[key])
                    if (
                        times is self._ready_at or status["target"] != "off"
                    ) and status["error"] in (None, MODE_WAIT):
                        status["error"] = MODE_WAIT
                        status["wait_until"] = max(
                            status["wait_until"] or 0, times[key]
                        )
            status.update(enabled=self.enabled, forced=self.forced.get(key))
            if not status["error"]:
                status["error"] = _check_device(
                    self.hass, device, strategy, actual, status["command"]
                )

            previous = self.memory.get(key, {})
            override = self._override.pop(key, None)
            if key in self._blocked:
                memory, send, check = {"manual": True, "blocked": True}, None, None
            elif override is True:
                memory, send, check = {"manual": True}, None, None
            elif not self.enabled:
                memory = {} if override is False else previous
                send = check = None
            else:
                # Keep observing inputs and explicit overrides. A provisional
                # valve reading must neither trigger a retry nor imply Manual.
                memory, send, check = control(
                    previous,
                    actual if self.startup_until is None else None,
                    status,
                    stamp,
                    resume or override is False,
                )
            if (
                send is not None
                and status["actual"] == "off"
                and previous.get("sent") != memory["sent"]
            ):
                # A re-opening valve can report heat with its old target first.
                try:
                    memory["intermediate"] = strategy.command(
                        number(device.attributes["temperature"])
                    )
                except KeyError, ValueError:
                    pass
            if check is not None:
                deadline = min(deadline, check)
            self._arm(key, deadline)
            if memory != previous:
                # Only a journal write can stall the next room in this batch.
                if self._changed and self._batch_timer is None:
                    self._batch_timer = self.hass.loop.call_later(
                        MAX_BATCH_WAIT, self._flush_batch
                    )
                self.memory[key] = memory
                try:
                    await self.save()
                    if send is not None and (
                        key in self._queued or key in self._override
                    ):
                        # Another input arrived while flushing. Let its evaluation
                        # decide without counting an unsent order.
                        self.memory[key] = previous
                        await self.save()
                        return
                except HomeAssistantError, OSError:
                    _LOGGER.exception(
                        "Échec du journal pour %s, pilotage suspendu", climate
                    )
                    self._blocked.add(key)
                    self.memory[key] = memory = {"manual": True, "blocked": True}
                    send = None
            if not self._active:
                return
            if key in self._blocked:
                status["error"] = (
                    "Journal inaccessible. Vérifiez le stockage puis réactivez Auto."
                )
            if send is not None:
                try:
                    await self._dispatch(climate, send)
                except (HomeAssistantError, ValueError) as exc:
                    _LOGGER.warning("Échec de commande %s : %s", climate, exc)
                    status["error"] = "Échec de transmission"
            # A matching echo ends the visible wait, but the journal stays
            # open for late replies until the last verification deadline.
            status.update(
                manual=bool(memory.get("manual")),
                pending="sent" in memory
                and actual != memory["order"]
                and stamp < memory["sent"] + CHECKS[-1],
                fault=status["error"] not in (None, CONTACT_WAIT, MODE_WAIT),
            )
            if not self.enabled:
                Decision("disabled").publish(status)
            elif status["manual"]:
                Decision("manual").publish(status)
            if status["fault"] or not self.enabled or status["manual"]:
                status["wait_until"] = None
            for field in ("profile", "next_profile"):
                profile = planner.room["profiles"].get(status[field])
                status[field + "_name"] = profile["name"] if profile else None
            if self.status.get(key) != status:
                self.status[key] = status
                self._changed = True
            if self._changed and not self._queued:
                self._flush_batch()

    @callback
    def _flush_batch(self):
        self._changed = False
        if self._batch_timer is not None:
            self._batch_timer.cancel()
            self._batch_timer = None
        self.notify()

    async def _dispatch(self, climate, command: Command):
        service = "set_temperature" if "temperature" in command else "set_hvac_mode"
        # Only state feedback confirms the request, never RPC completion.
        await self.hass.services.async_call(
            "climate", service, {"entity_id": climate, **command}
        )
