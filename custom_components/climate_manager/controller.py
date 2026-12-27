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
from .engine import CHECKS, MISSING, Planner, control
from .strategy import Command, Decision, setpoint

_LOGGER = logging.getLogger(__name__)
_STARTUP_UNTIL = HassKey[datetime](f"{DOMAIN}_startup_until")
STARTUP_DELAY = timedelta(seconds=60)
# Publish partial results if another room's journal write is slow.
MAX_BATCH_WAIT = 0.05
DEVICE_WAIT = "En attente de stabilisation"
MODE_WAIT = "Stabilisation de la règle commune"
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
        self.learning = None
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
        self._last_inputs = {}
        self._mode_holds = {}
        self._resume_inputs = {}
        self._ready_at = {}
        self._override = {}
        self._blocked = set()
        self.startup_until = None

    def inherit_holds(self, previous, kept):
        """Keep pending holds while replacing listeners after a panel edit."""
        for key in kept:
            planner, old = self.planners[key], previous.planners[key]
            if planner.shared == old.shared and planner.room == {
                **old.room,
                "name": planner.room["name"],
            }:
                planner.local.delays = old.local.delays.copy()
                planner.common.delays = old.common.delays.copy()
                planner.last_stop = old.last_stop
                if key in previous.status:
                    self.status[key] = previous.status[key]
                if key in previous._last_inputs:
                    self._last_inputs[key] = previous._last_inputs[key]
            if key in previous._ready_at:
                self._ready_at[key] = previous._ready_at[key]
            if planner.shared == old.shared and key in previous._resume_inputs:
                self._resume_inputs[key] = previous._resume_inputs[key]
                if key in previous._mode_holds:
                    self._mode_holds[key] = previous._mode_holds[key]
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
            if before != after and e in planner.room["contacts"]:
                # Coalescing refreshes must not lose an intervening outage.
                planner.observe_contact(e, new, event.time_fired_timestamp)
            # Restore comfort on the next ambient reading during an early drop.
            probe = planner.room.get("temperature_sensor")
            coasting = self.status.get(key, {}).get("source") == "prestop"
            watch_air = e in planner.conditions.entities or (
                coasting and e == (probe or planner.room["climate"])
            )
            if e == probe and not watch_air:
                continue
            if e == planner.room["climate"]:
                if (
                    before == after
                    and old
                    and new
                    and not watch_air
                    and all(
                        old.attributes.get(a) == new.attributes.get(a)
                        for a in DEVICE_FIELDS
                    )
                ):
                    continue
                if after in MISSING:
                    self._ready_at.pop(key, None)
                elif before in MISSING and old:
                    self._ready_at[key] = new.last_changed.timestamp() + 30
                if self.enabled and after not in MISSING and new.context.user_id:
                    strategy = planner.strategy
                    reported = strategy.reported(new)
                    if before != after or reported != strategy.reported(old):
                        self._override[key] = not strategy.is_resume(reported)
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

    def _stabilize(self, key, stamp, status, deadline):
        """Keep both wake-ups, displaying only the hold that ends last."""
        # Only a change of an opted-in rule can resume Auto, never a noisy
        # input that leaves the active rule unchanged or an unavailable sensor.
        after = self.planners[key].common.resume
        before = self._resume_inputs.get(key, after)
        self._resume_inputs[key] = after
        if before is None or after is None:
            self._mode_holds.pop(key, None)
        elif before[1] != after[1]:
            pending = self._mode_holds.pop(key, None)
            origin = pending[0] if pending and stamp < pending[1] else before
            # A higher-priority rule without Auto can mask and unmask a
            # presence rule (e.g. humidity). Neither change should release Manual.
            winner = min(origin, after, key=lambda item: item[0])
            if winner[1] and after[1] != origin[1]:
                self._mode_holds[key] = origin, stamp + 60
        mode = self._mode_holds.get(key)
        ready = self._ready_at.get(key)
        changed = mode is not None and stamp >= mode[1]
        if changed:
            del self._mode_holds[key]
        elif mode:
            deadline = min(deadline, mode[1])
        if ready is not None:
            if stamp >= ready:
                del self._ready_at[key]
                ready = None
            else:
                deadline = min(deadline, ready)

        # A confirmed opening can stop heating even during a mode change.
        if mode and not changed and status["target"] != "off":
            ready = max(ready or 0, mode[1])
        if ready and not status["error"]:
            device = key in self._ready_at
            status.update(
                wait_reason="device" if device else "mode",
                error=DEVICE_WAIT if device else MODE_WAIT,
                wait_until=ready,
            )
        return changed, deadline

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
            learning = self.learning if self.enabled else None
            previous_rules = planner.common.codes, planner.local.codes
            status, slot, deadline = planner.evaluate(
                now,
                state,
                self.forced.get(key),
                learning.plan_start if learning else None,
                learning.plan_stop if learning else None,
            )
            climate = planner.room["climate"]
            device = state(climate)
            actual = strategy.reported(device)
            status["actual"] = setpoint(actual)

            mode_changed, deadline = self._stabilize(key, stamp, status, deadline)
            # Show provisional readings, but never infer a manual change or a
            # 5 °C resume from them. Explicit user actions take precedence.
            stable = self.startup_until is None and key not in self._ready_at
            at_resume = stable and strategy.is_resume(actual)
            last_slot, was_resume = self._last_inputs.get(key, (slot, False))
            self._last_inputs[key] = slot, at_resume
            resume = mode_changed or slot != last_slot or (at_resume and not was_resume)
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
                resume = resume or override is False
                memory, send, check = control(
                    previous, actual if stable else None, status, stamp, resume
                )
            if (
                send is not None
                and status["actual"] == "off"
                and previous.get("sent") != memory["sent"]
            ):
                # A re-opening valve can report heat with its old target first.
                if (value := strategy.reported_temperature(device)) is not None:
                    memory["intermediate"] = strategy.command(value)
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
                        if resume:
                            # Roll back the unsent order, not the user's return
                            # to Auto. A newer explicit action still wins.
                            self._override.setdefault(key, False)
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
                status.pop("wait_reason", None)
                status["error"] = (
                    "Journal inaccessible. Vérifiez le stockage puis réactivez Auto."
                )
            if send is not None:
                try:
                    await self._dispatch(climate, send)
                    if (
                        status["source"] == "preheat"
                        and status["preheat"]["state"] == "ready"
                    ):
                        self.learning.sent(key, status["preheat"], stamp)
                        status["preheat"].update(state="active", start=stamp)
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
                fault=status["error"] is not None and "wait_reason" not in status,
            )
            if not self.enabled or status["manual"] or status["error"]:
                status.pop("preheat", None)
            if not self.enabled:
                Decision("disabled").publish(status)
            elif status["manual"]:
                Decision("manual").publish(status)
            if status["fault"] or not self.enabled or status["manual"]:
                status["wait_until"] = None
                status["contact"] = None
                status["window"] = None
            if status["source"] == "prestop":
                planner.last_stop = status["next"]
            for field in ("profile", "next_profile"):
                profile = planner.room["profiles"].get(status[field])
                status[field + "_name"] = profile["name"] if profile else None
            # Starting or cancelling a delay can leave the setpoint unchanged.
            if self.status.get(key) != status or previous_rules != (
                planner.common.codes,
                planner.local.codes,
            ):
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
