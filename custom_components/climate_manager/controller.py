"""One event-driven controller per HA entry, with a durable command journal."""

import asyncio
import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from enum import Enum, auto
from functools import partial
from random import uniform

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

from .conditions import MISSING, local_rules, number
from .const import DOMAIN
from .engine import CHECKS, Planner, control
from .measurements import MEASUREMENT_FIELDS, probes
from .strategy import Command, Decision, aligned, profile_style, setpoint

_LOGGER = logging.getLogger(__name__)
_STARTUP_UNTIL = HassKey[datetime](f"{DOMAIN}_startup_until")
STARTUP_DELAY = timedelta(seconds=60)
# Publish partial results if another room's journal write is slow.
MAX_BATCH_WAIT = 0.05
DEVICE_WAIT = "En attente de stabilisation"
DEVICE_FIELDS = (
    "hvac_modes",
    "supported_features",
    "min_temp",
    "max_temp",
    "target_temp_step",
    "temperature",
)
USER_ACTIONS = {"set_temperature", "set_hvac_mode", "turn_on", "turn_off", "toggle"}


async def finish_mutation(work):
    """Keep the caller's locks until the write and its consequences have settled."""
    task = asyncio.ensure_future(work)
    cancelled = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            # Even a second cancellation must not interrupt recovery.
            cancelled = exc
        except Exception:
            break
    if cancelled:
        try:
            task.result()
        except Exception as exc:
            raise cancelled from exc
        raise cancelled
    return task.result()


class JournalResult(Enum):
    PROCEED = auto()
    ABORT = auto()
    SUSPEND = auto()


def _check_device(
    hass, device, strategy, actual, command
) -> tuple[str | None, str | None]:
    """Return a stable code and a display message if the command must be held."""
    if actual is None:
        return "thermostat_unavailable", "Thermostat ou consigne indisponible"
    if command is None:
        return None, None
    if device.state not in (strategy.mode, "off"):
        return "incompatible_mode", "Mode du thermostat incompatible"
    if hass.config.units.temperature_unit != UnitOfTemperature.CELSIUS:
        return "incompatible_unit", "Configurer Home Assistant en degrés Celsius"
    attrs = device.attributes
    modes = attrs.get("hvac_modes") or []
    if (
        not isinstance(modes, (list, tuple, set))
        or strategy.mode not in modes
        or command["hvac_mode"] not in modes
    ):
        return "unsupported_mode", "Mode demandé non pris en charge"
    if command["hvac_mode"] == "off":
        return None, None
    target = command["temperature"]
    features = attrs.get("supported_features")
    if (
        not isinstance(features, int)
        or not features & ClimateEntityFeature.TARGET_TEMPERATURE
    ):
        return "unsupported_setpoint", "Consigne simple non prise en charge"
    try:
        low = number(attrs.get("min_temp", 0))
        high = number(attrs.get("max_temp", 100))
        if not low <= target <= high:
            return "setpoint_out_of_range", "Consigne hors limites du thermostat"
        if attrs.get("target_temp_step") is not None:
            step = number(attrs["target_temp_step"])
            if not aligned(target - low, step):
                return "incompatible_step", "Pas de consigne incompatible"
    except ValueError, OverflowError:
        return "invalid_capabilities", "Caractéristiques du thermostat invalides"
    return None, None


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
        self.analysis = {}
        self.planners = {r["id"]: Planner(config, r) for r in config["rooms"]}
        self._watched = defaultdict(set)
        self._timers = {}
        self._waiting = {}
        self._last_valve = None
        self._next_send = 0
        self._listeners = []
        self.lock = asyncio.Lock()
        self._active = False
        self._queued = set()
        self._changed = False
        self._batch_timer = None
        self._at_resume = set()
        self._ready_at = {}
        self._override = {}
        self._requested_temperature = {}
        self._blocked = set()
        self.startup_until = None

    def inherit_trips(self, previous, kept):
        for key in kept:
            planner, old = self.planners[key], previous.planners[key]
            if (
                planner.vacation
                and old.vacation
                and (planner.vacation["return_entity"] == old.vacation["return_entity"])
            ):
                planner.trip = old.trip

    def inherit_holds(self, previous, kept):
        """Keep pending holds while replacing listeners after a panel edit."""

        def targets(room):
            return {k: v["temperature"] for k, v in room["profiles"].items()}

        self._last_valve = previous._last_valve
        self._next_send = previous._next_send
        for key in kept:
            planner, old = self.planners[key], previous.planners[key]
            # The planner checks the active profile and its limits on every
            # decision. An unrelated edit must not interrupt a weather hold.
            planner.adaptive = old.adaptive
            # Editing disabled rules must not restart a minimum duration.
            if (
                planner.shared == old.shared
                and planner.vacation == old.vacation
                and local_rules(planner.room) == local_rules(old.room)
                and targets(planner.room) == targets(old.room)
                and all(
                    planner.room.get(k) == old.room.get(k)
                    for k in (planner.room.keys() | old.room.keys())
                    - MEASUREMENT_FIELDS
                    - {"name", "manual_duration", "rules", "profiles"}
                )
            ):
                planner.local.hold = old.local.hold
                planner.common.hold = old.common.hold
                planner.last_stop = old.last_stop
                if key in previous.status:
                    self.status[key] = previous.status[key]
            if key in previous._at_resume:
                self._at_resume.add(key)
            if key in previous._ready_at:
                self._ready_at[key] = previous._ready_at[key]
            if key in previous._override:
                self._override[key] = previous._override[key]
            if key in previous._requested_temperature:
                self._requested_temperature[key] = previous._requested_temperature[key]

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
        self._waiting.clear()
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
        await finish_mutation(self._refresh(room_id))

    def manual_command(self, key, temperature, auto_target=None):
        """Check the current room and valve again before a manual adjustment."""
        if not self._active or not self.enabled or key in self._blocked:
            raise ValueError("Réglage indisponible pendant la suspension du pilotage")
        status = self.status[key]
        displayed = status["actual"] if status["source"] == "gap" else status["target"]
        if auto_target is None:
            if not self.memory.get(key, {}).get("manual"):
                raise ValueError("La pièce n’est plus en mode Manuel")
        elif displayed != number(auto_target):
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
        _, error = _check_device(
            self.hass, device, strategy, strategy.reported(device), command
        )
        if error:
            raise ValueError(error)
        # A manual adjustment must never switch HVAC mode or turn on the valve.
        return {"entity_id": climate, "temperature": command["temperature"]}

    async def async_recalculate(self, room_id=None):
        """Re-evaluate without clearing holds or restarting pending retries."""
        for key in self.planners if room_id is None else (room_id,):
            await self._refresh(key)

    async def async_enable(self, enabled):
        """Cancel pending orders on pause. Keep individual manual holds."""
        await finish_mutation(self._set_enabled(enabled))

    async def _set_enabled(self, enabled):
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
        await finish_mutation(self._set_forced(key, profile))

    async def _set_forced(self, key, profile):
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
    def ambient_changed(self, key):
        """Check comfort during an early stop, including on sensor expiry."""
        if self.status.get(key, {}).get("source") == "prestop":
            self._queue(key)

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
            coasting = self.status.get(key, {}).get("source") == "prestop"
            watch_air = e in planner.conditions.entities or (
                coasting and not probes(planner.room) and e == planner.room["climate"]
            )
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
                elif before in MISSING:
                    self._ready_at[key] = new.last_changed.timestamp() + 30
                if self.enabled and after not in MISSING:
                    self._valve_change(key, planner.strategy, old, new)
            self._queue(key)

    def _valve_change(self, key, strategy, old, new):
        """Distinguish another adjustment from a delayed service confirmation."""
        reported, prior = strategy.reported(new), strategy.reported(old)
        if old and old.state == new.state and reported == prior:
            return
        requested = self._requested_temperature.pop(key, None)
        if requested is not None and requested == setpoint(reported):
            return
        if new.context.user_id:
            self._override[key] = not strategy.is_resume(reported)
        elif (
            self.memory.get(key, {}).get("manual")
            and self.startup_until is None
            and key not in self._ready_at
            and reported is not None
            and prior is not None
            and not strategy.is_resume(reported)
        ):
            # A physical adjustment has no Home Assistant user context.
            self._override.setdefault(key, True)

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
                self._requested_temperature[key] = args.get("temperature")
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
        """Ignore provisional readings while a thermostat comes back online."""
        ready = self._ready_at.get(key)
        if ready is None:
            return deadline
        if stamp >= ready:
            del self._ready_at[key]
            return deadline
        if not status["error"]:
            status.update(wait_reason="device", error=DEVICE_WAIT, wait_until=ready)
        return min(deadline, ready)

    def _can_send(self, key, stamp):
        """Queue room IDs in arrival order, never stale commands."""
        if self.planners[key].room["climate"] == self._last_valve:
            return True
        self._waiting[key] = None
        return stamp >= self._next_send and key == next(iter(self._waiting))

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
            previous_trip = planner.trip
            status, _, deadline = planner.evaluate(
                now,
                state,
                self.forced.get(key),
                learning.plan_start if learning else None,
                learning.plan_stop if learning else None,
                learning.comfort_estimate if learning else None,
            )
            climate = planner.room["climate"]
            device = state(climate)
            actual = strategy.reported(device)
            status["actual"] = setpoint(actual)

            # Loss and recovery can be coalesced into one refresh. Check the
            # recovery marker before _stabilize consumes it, even on a late wake.
            lost_contact = (
                device is None or device.state in MISSING or key in self._ready_at
            )
            deadline = self._stabilize(key, stamp, status, deadline)
            # Show provisional readings, but never infer a manual change or a
            # 5 °C resume from them. Explicit user actions take precedence.
            stable = self.startup_until is None and key not in self._ready_at
            at_resume = stable and strategy.is_resume(actual)
            resume = at_resume and key not in self._at_resume
            if at_resume:
                self._at_resume.add(key)
            else:
                self._at_resume.discard(key)
            status.update(
                enabled=self.enabled, forced=self.forced.get(key), manual_until=None
            )
            if not status["error"]:
                status["error_code"], status["error"] = _check_device(
                    self.hass, device, strategy, actual, status["command"]
                )

            previous = self.memory.get(key, {})
            override = self._override.pop(key, None)
            if key in self._blocked:
                memory, send, check = {"manual": True, "blocked": True}, None, None
            elif not self.enabled:
                memory = previous
                if override is not None:
                    memory = {"manual": True} if override else {}
                send = check = None
            else:
                if override is not None:
                    resume = not override
                memory, send, check = control(
                    {"manual": True} if override else previous,
                    actual if stable else None,
                    status,
                    stamp,
                    resume,
                    lost_contact=lost_contact,
                    queued=key in self._waiting,
                    duration=planner.room.get("manual_duration", "next"),
                    auto_target=planner.auto_target
                    if self.startup_until is None
                    else None,
                )
            if send is not None and not self._can_send(key, stamp):
                # Do not journal an unsent order or consume a retry. An expired
                # manual hold or explicit return to Auto must still take effect.
                # Keep the valve reading as a baseline for physical adjustments.
                memory = (
                    {"order": actual}
                    if resume or lost_contact or previous.get("manual") or not previous
                    else previous
                )
                send = None
            else:
                self._waiting.pop(key, None)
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
            if self._waiting and key == next(iter(self._waiting)):
                deadline = min(deadline, self._next_send)
            self._arm(key, deadline)
            if memory != previous or planner.trip != previous_trip:
                await finish_mutation(
                    self._commit_cycle(
                        key, status, actual, stamp, previous, memory, send, resume
                    )
                )
            else:
                self._publish_cycle(key, status, actual, stamp, memory)
            # Only wake the next room. Its normal timer and state listeners
            # remain active if a decision changes sooner.
            if self._active and self._waiting:
                first = next(iter(self._waiting))
                if first in self._timers and self._timers[first][0] > self._next_send:
                    self._arm(first, self._next_send)

    async def _write_journal(self, key, previous, memory, send, resume):
        """Compensate an interrupted dispatch before the next cycle can run."""
        if self._changed and self._batch_timer is None:
            self._batch_timer = self.hass.loop.call_later(
                MAX_BATCH_WAIT, self._flush_batch
            )
        self.memory[key] = memory
        try:
            await self.save()
            if send is not None and (
                not self._active or key in self._queued or key in self._override
            ):
                self.memory[key] = previous
                if resume:
                    # Restore Auto, unless a newer explicit action superseded it.
                    self._override.setdefault(key, False)
                await self.save()
                return JournalResult.ABORT
        except HomeAssistantError, OSError:
            _LOGGER.exception(
                "Échec du journal pour %s, pilotage suspendu",
                self.planners[key].room["climate"],
            )
            self._blocked.add(key)
            self.memory[key] = {"manual": True, "blocked": True}
            return JournalResult.SUSPEND
        return JournalResult.PROCEED

    async def _commit_cycle(
        self, key, status, actual, stamp, previous, memory, send, resume
    ):
        result = await self._write_journal(key, previous, memory, send, resume)
        if result is JournalResult.ABORT or not self._active:
            return
        if result is JournalResult.SUSPEND:
            send = None
        if send is not None:
            climate = self.planners[key].room["climate"]
            self._last_valve = climate
            self._next_send = dt_util.now().timestamp() + uniform(1, 2)
            try:
                # When already heating, a retry only needs the temperature,
                # just like a manual adjustment from the panel.
                temperature_only = (
                    "temperature" in send
                    and actual["hvac_mode"] == send["hvac_mode"]
                    and previous.get("sent") == memory["sent"]
                    and previous.get("order") == send
                )
                await self._dispatch(climate, send, temperature_only)
                if (
                    status["source"] == "preheat"
                    and status["preheat"]["state"] == "ready"
                ):
                    self.learning.sent(key, status["preheat"], stamp)
                    status["preheat"].update(state="active", start=stamp)
            except (HomeAssistantError, ValueError) as exc:
                _LOGGER.warning("Échec de commande %s : %s", climate, exc)
                # A failed retry must not reset an ongoing confirmation alert.
                status["error_code"] = status["error_code"] or "transmission_failed"
                status["error"] = "Échec de transmission"
        if self._active:
            self._publish_cycle(key, status, actual, stamp, self.memory[key])

    def _publish_cycle(self, key, status, actual, stamp, memory):
        planner = self.planners[key]
        if key in self._blocked:
            status.pop("wait_reason", None)
            status["error_code"] = "journal_unavailable"
            status["manual_until"] = None
            status["error"] = (
                "Journal inaccessible. Vérifiez le stockage puis réactivez Auto."
            )
        # A matching echo ends the visible wait, but the journal stays
        # open for late replies until the last verification deadline.
        status.update(
            manual=bool(memory.get("manual")),
            pending="sent" in memory
            and actual != memory["order"]
            and stamp < memory["sent"] + CHECKS[-1],
            fault=status["error_code"] is not None,
        )
        if not status["manual"]:
            self._requested_temperature.pop(key, None)
        if not self.enabled or status["manual"] or status["error"]:
            status.pop("preheat", None)
        if not self.enabled:
            Decision("disabled").publish(status)
        elif status["manual"]:
            # Keep the resolved profile for display only. Never publish its
            # target as the active command, or keep it across a rule change.
            if profile := planner.room["profiles"].get(status["profile"]):
                status["paused_profile"] = {
                    "name": profile["name"],
                    "temperature": profile["temperature"],
                    "tolerance": profile["tolerance"],
                    **profile_style(profile),
                }
            Decision("manual").publish(status)
        if not self.enabled or status["manual"]:
            planner.adaptive = None
        if status["fault"] or not self.enabled or status["manual"]:
            status["wait_until"] = None
            status["contact"] = None
            status["window"] = None
        if status["source"] == "prestop":
            planner.last_stop = status["next"]
        for field in ("profile", "next_profile"):
            profile = planner.room["profiles"].get(status[field])
            status[field + "_name"] = profile["name"] if profile else None
            if field == "profile" and profile and profile["tolerance"]:
                status["tolerance"] = profile["tolerance"]
            if profile and (style := profile_style(profile)):
                status[field + "_style"] = style
        # A forced profile can mask changes to the underlying schedule.
        # Publish both snapshots together, even across a slow journal write.
        analysis = planner.explain()
        if "tolerance" in status:
            if status["source"] in ("preheat", "prestop", "return"):
                analysis["adjustment"] = {"reason": "lead"}
            elif planner.adaptive:
                analysis["adjustment"] = planner.adaptive.trace
            else:
                analysis["adjustment"] = {"reason": "minimum"}
        if self.status.get(key) != status or self.analysis.get(key) != analysis:
            self.analysis[key] = analysis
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

    async def _dispatch(self, climate, command: Command, temperature_only):
        service = "set_temperature" if "temperature" in command else "set_hvac_mode"
        data = {"temperature": command["temperature"]} if temperature_only else command
        # Only state feedback confirms the request, never RPC completion.
        await self.hass.services.async_call(
            "climate", service, {"entity_id": climate, **data}
        )
