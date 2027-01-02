"""Lifecycle and durable state of one Climate Manager instance."""

import asyncio
from functools import partial
from pathlib import Path

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.json import save_json
from homeassistant.util.json import load_json

from .const import DOMAIN, OUTDOOR, SOLAR, device_key
from .controller import Controller, finish_mutation
from .engine import RETRIES
from .formats import API_VERSION, STORAGE_VERSION, read_storage
from .measurements import RoomTemperature, check_external, listen, probes
from .strategy import STRATEGIES
from .vacation import Trip
from .validation import validate


def storage_path(hass, entry_id):
    return Path(hass.config.path(".storage", f"{DOMAIN}.{entry_id}"))


def _valid_echoes(record, strategy):
    target = strategy.valid_command
    # One entry per possible setpoint and off. Legacy echo and order
    # could each be an off-grid reading accepted by valid_command.
    limit = int((strategy.maximum - strategy.minimum) / strategy.step) + 2
    legacy = 2
    echoes = record["echoes"]
    if not isinstance(echoes, list) or not 2 <= len(echoes) <= limit + legacy:
        return False
    seen = []
    for item in echoes:
        if not (
            isinstance(item, dict)
            and item.keys() == {"echo", "until"}
            and target(command := item["echo"])
            and command not in seen
            and command != record.get("order")
            and type(item["until"]) in (int, float)
            and 0 <= item["until"] < 1e11
        ):
            return False
        seen.append(command)
    if "sent" in record and target(record.get("order")):
        seen.append(record["order"])
    return (
        sum(
            "temperature" in c and not strategy.valid_temperature(c["temperature"])
            for c in seen
        )
        <= legacy
    )


def valid_memory(record, strategy):
    """Reject incomplete journal entries rather than treat them as new orders."""
    if not isinstance(record, dict):
        return False
    if not record:
        return True
    if record.get("manual") is True:
        if record.keys() == {"manual", "since", "auto_target"}:
            return (
                type(record["since"]) in (int, float)
                and 0 <= record["since"] < 1e11
                and (
                    record["auto_target"] in (None, "gap")
                    or strategy.valid_temperature(record["auto_target"])
                )
            )
        return record.keys() == {"manual"} or (
            record.keys() == {"manual", "blocked"} and record["blocked"] is True
        )

    target = strategy.valid_command

    if "echoes" in record:
        if not _valid_echoes(record, strategy):
            return False
        record = {k: v for k, v in record.items() if k != "echoes"}
        if not record:
            return True
    elif "echo" in record or "until" in record:
        if not (
            target(record.get("echo"))
            and type(record.get("until")) in (int, float)
            and 0 <= record["until"] < 1e11
        ):
            return False
        record = {k: v for k, v in record.items() if k not in ("echo", "until")}
        if not record:
            return True
    if not target(record.get("order")):
        return False
    if record.keys() == {"order"}:
        return True
    keys = {"order", "before", "sent", "step", "previous"}
    return (
        keys <= record.keys() <= keys | {"intermediate", "retry"}
        and target(record["before"])
        and all(
            record.get(k) is None or target(record[k])
            for k in ("previous", "intermediate")
        )
        and type(record["sent"]) in (int, float)
        and 0 <= record["sent"] < 1e11
        and (
            "retry" not in record
            or type(record["retry"]) in (int, float)
            and record["sent"] + RETRIES[0] <= record["retry"] < 1e11
        )
        and type(record["step"]) is int
        and record["step"] in (0, 1, 2)
    )


def _store_journal(state):
    """Keep the original v9 records readable on rollback."""
    for key, record in state["memory"].items():
        if "retry" in record:
            record = state["memory"][key] = record.copy()
            state.setdefault("last_retries", {})[key] = record.pop("retry")
        if "echoes" not in record:
            continue
        entry = record.copy()
        *older, latest = entry.pop("echoes")
        state["memory"][key] = {**entry, **latest}
        state.setdefault("older_echoes", {})[key] = older


def _restore_journal(state):
    """Recombine the optional v9 extensions before validating every record."""
    memory = state.get("memory")
    if not isinstance(memory, dict):
        raise ValueError("Format de stockage incompatible")
    retries = state.get("last_retries", {})
    if not isinstance(retries, dict):
        raise ValueError("Journal de pilotage incomplet ou invalide")
    memory = memory.copy()
    for key, retry in retries.items():
        if not isinstance(record := memory.get(key), dict) or "retry" in record:
            raise ValueError("Journal de pilotage incomplet ou invalide")
        memory[key] = {**record, "retry": retry}
    if "older_echoes" not in state:
        return memory
    extras = state["older_echoes"]
    if not isinstance(extras, dict) or not extras:
        raise ValueError("Journal de pilotage incomplet ou invalide")
    for key, older in extras.items():
        current = memory.get(key)
        if not (
            isinstance(current, dict)
            and {"echo", "until"} <= current.keys()
            and "echoes" not in current
            and isinstance(older, list)
            and older
        ):
            raise ValueError("Journal de pilotage incomplet ou invalide")
        record = current.copy()
        latest = {"echo": record.pop("echo"), "until": record.pop("until")}
        memory[key] = {**record, "echoes": [*older, latest]}
    return memory


class Manager:
    """Serialize panel edits separately from the controller's command journal."""

    def __init__(self, hass: HomeAssistant, entry_id: str):
        self.hass = hass
        self.entry_id = entry_id
        self.path = storage_path(hass, entry_id)
        self.lock = asyncio.Lock()
        self._writes = asyncio.Lock()
        self._notification = None
        self._published = {}
        self.temperatures = {}
        self._measurement_listeners = []
        self._enabled = None
        self._context = None
        self.active = False
        self.config = {"common_rules": [], "rooms": []}
        self.memory = {}
        self.revision = 0

    async def load(self):
        # Only a missing file denotes a new installation. A JSON null is invalid.
        missing = {}
        original = await self.hass.async_add_executor_job(load_json, self.path, missing)
        if original is missing:
            self._make_controller()
            return
        state = read_storage(original)
        memory = _restore_journal(state)
        validate(state.get("config"))
        if type(state.get("revision")) is not int or state["revision"] < 0:
            raise ValueError("Révision de configuration invalide")
        rooms = {r["id"]: r for r in state["config"]["rooms"]}
        if not memory.keys() <= rooms.keys() or not all(
            valid_memory(memory.get(key), STRATEGIES[room["strategy"]])
            for key, room in rooms.items()
        ):
            raise ValueError("Journal de pilotage incomplet ou invalide")
        forced = state.get("forced")
        if (
            not isinstance(state.get("enabled"), bool)
            or not isinstance(forced, dict)
            or not all(
                key in rooms
                and isinstance(profile, str)
                and profile in rooms[key]["profiles"]
                for key, profile in forced.items()
            )
        ):
            raise ValueError("État de pilotage invalide")
        self.config = state["config"]
        self.memory = memory
        self.revision = state["revision"]
        self._make_controller()
        trips = state.get("trips", {})
        if not isinstance(trips, dict) or not trips.keys() <= rooms.keys():
            raise ValueError("État des vacances invalide")
        for key, row in trips.items():
            self.ctrl.planners[key].trip = Trip.restore(row)
        self.ctrl.enabled = state["enabled"]
        self.ctrl.forced = forced
        if state is not original:
            backup = self.path.with_name(f"{self.path.name}.v{original['version']}.bak")
            await self.hass.async_add_executor_job(
                partial(
                    save_json, str(backup), original, private=True, atomic_writes=True
                )
            )
            await self.persist()

    def _make_controller(self):
        self.ctrl = Controller(
            self.hass, self.config, self.memory, self.persist, self.notify
        )

    @callback
    def notify(self):
        """Let the panel and sensors read the latest snapshot once per loop turn."""
        if self.active and self._notification is None:
            self._notification = self.hass.loop.call_soon(self._publish)

    @callback
    def _publish(self):
        self._notification = None
        # Status objects are replaced on changes. Configuration and startup
        # transitions still require a full refresh even with identical targets.
        if self._enabled != self.ctrl.enabled:
            self._enabled = self.ctrl.enabled
            for temperature in self.temperatures.values():
                temperature.refresh()
        context = self.revision, self.ctrl.startup_until
        status = self.ctrl.status
        changed = None
        if context == self._context:
            changed = {
                key
                for key, value in status.items()
                if self._published.get(key) is not value
            }
        self._context = context
        self._published = status.copy()
        async_dispatcher_send(self.hass, DOMAIN, changed)

    def live_state(self):
        return {
            "revision": self.revision,
            "status": self.ctrl.status,
            "startup_until": self.ctrl.startup_until,
        }

    def snapshot(self):
        registry = er.async_get(self.hass)
        return {
            **self.live_state(),
            "version": API_VERSION,
            "config": self.config,
            "analysis": {
                key: {
                    "sensor": registry.async_get_entity_id(
                        "sensor", DOMAIN, f"{device_key(self.entry_id, key)}:source"
                    ),
                    "ambient_sensor": registry.async_get_entity_id(
                        "sensor", DOMAIN, f"{device_key(self.entry_id, key)}:ambient"
                    ),
                    "measurement_fault": registry.async_get_entity_id(
                        "binary_sensor",
                        DOMAIN,
                        f"{device_key(self.entry_id, key)}:measurement_fault",
                    ),
                    "target_sensor": registry.async_get_entity_id(
                        "sensor", DOMAIN, f"{device_key(self.entry_id, key)}:target"
                    ),
                    "definition": planner.definition,
                    "local_definition": planner.local_definition,
                    "entities": sorted(planner.conditions.entities),
                }
                for key, planner in self.ctrl.planners.items()
            },
        }

    async def persist(self, *, new_config=None):
        # A failed disk write must reach the controller BEFORE an HVAC call.
        # HA Store.async_save logs some write failures without propagating them.
        async with self._writes:
            state = {
                "version": STORAGE_VERSION,
                "enabled": self.ctrl.enabled,
                "forced": self.ctrl.forced.copy(),
                "revision": self.revision if new_config is None else self.revision + 1,
                "config": self.config if new_config is None else new_config,
                # The controller replaces journal records, never edits them in place.
                "memory": self.memory.copy(),
            }
            trips = {k: list(p.trip) for k, p in self.ctrl.planners.items() if p.trip}
            if trips:
                state["trips"] = trips
            _store_journal(state)
            await finish_mutation(
                self.hass.async_add_executor_job(
                    partial(
                        save_json,
                        str(self.path),
                        state,
                        private=True,
                        atomic_writes=True,
                    )
                )
            )

    async def set_temperature(self, key, profile, value):
        """A profile edit changes no subscriptions. Only recalculate that room."""
        planner = self.ctrl.planners[key]
        profiles = planner.room["profiles"]
        if profile not in profiles:
            raise ValueError("Profil inconnu")
        if profiles[profile]["temperature"] == value:
            return
        updated = {**profiles[profile], "temperature": value}
        room = {**planner.room, "profiles": {**profiles, profile: updated}}
        rooms = [room if r["id"] == key else r for r in self.config["rooms"]]
        config = {**self.config, "rooms": rooms}
        validate(config)
        await finish_mutation(self._save_edit(config, room))

    async def _save_edit(self, config, room=None):
        """Publish a lightweight edit only after its new revision is durable."""
        async with self.ctrl.lock:
            await self.persist(new_config=config)
            self.config = self.ctrl.config = config
            if room is not None:
                self.ctrl.planners[room["id"]].room = room
            self.revision += 1
        if room is not None:
            await self.ctrl.async_recalculate(room["id"])
        self.notify()

    async def start(self, activating=(), previous=None):
        try:
            self.ctrl.learning = getattr(self, "learning", None)
            if self.ctrl.learning and self.ctrl.learning.config is not self.config:
                self.ctrl.learning.reconfigure()
            await self.ctrl.async_start()
            # Do not publish the temporary journal interlock as a device fault.
            for key in activating:
                await self.ctrl.async_mode(key, False)
        except BaseException:
            await self.ctrl.async_stop()
            raise
        self.active = True
        self._enabled = self.ctrl.enabled
        self.temperatures = {
            room["id"]: RoomTemperature(
                self, room, previous and previous.get(room["id"])
            )
            for room in self.config["rooms"]
            if probes(room)
        }
        if self.temperatures:
            self._measurement_listeners = listen(self.hass, self.temperatures.values())
        self.notify()

    async def stop(self):
        self.active = False
        for cancel in self._measurement_listeners:
            cancel()
        self._measurement_listeners.clear()
        for temperature in self.temperatures.values():
            await temperature.stop()
        self.temperatures = {}
        self._context = None
        self._published.clear()
        if self._notification is not None:
            self._notification.cancel()
            self._notification = None
        await self.ctrl.async_stop()

    async def replace(self, revision, config):
        """Apply one validated edit. Do not reuse holds for a different thermostat."""
        if revision != self.revision:
            raise ValueError(
                "Configuration modifiée ailleurs. Rechargez avant de reprendre."
            )
        validate(config)
        for room in config["rooms"]:
            if probes(room) or room.get("temperature_outputs"):
                check_external(self.hass, room)
        if config == self.config:
            return
        if all(
            self.config.get(k) == config.get(k)
            for k in (self.config.keys() | config.keys()) - {OUTDOOR, SOLAR}
        ):
            # Observation sensors never change the controller or its pending orders.
            await finish_mutation(
                self._save_edit({**config, "rooms": self.config["rooms"]})
            )
            return
        old = {r["id"]: r for r in self.config["rooms"]}
        kept = set()
        activating = []
        for room in config["rooms"]:
            key = room["id"]
            prior = old.get(key)
            if (
                not prior
                or room["climate"] != prior["climate"]
                or room["strategy"] != prior["strategy"]
            ):
                activating.append(key)
            else:
                kept.add(key)
        candidate = Controller(self.hass, config, {}, self.persist, self.notify)
        await candidate.async_prepare()
        await finish_mutation(self._activate(candidate, old, kept, activating))

    async def _activate(self, candidate, old, kept, activating):
        temperatures = self.temperatures
        await self.stop()
        previous = self.config, self.memory, self.revision
        stopped = self.ctrl
        self.config = candidate.config
        self.ctrl = candidate
        candidate.inherit_trips(stopped, kept)
        candidate.enabled = stopped.enabled
        candidate.forced = {
            k: v
            for k, v in stopped.forced.items()
            if k in kept and v in candidate.planners[k].room["profiles"]
        }
        candidate.memory.update((k, v) for k, v in self.memory.items() if k in kept)
        self.memory = candidate.memory
        # A power loss between saving settings and recording the very first
        # order must leave newly enabled rooms suspended, even on restart.
        for key in activating:
            self.memory[key] = {"manual": True, "blocked": True}
        self.revision += 1
        try:
            await self.persist()
        except Exception:
            await candidate.async_stop()
            self.config, self.memory, self.revision = previous
            self._make_controller()
            self.ctrl.inherit_trips(stopped, old)
            self.ctrl.enabled = stopped.enabled
            self.ctrl.forced = stopped.forced
            self.ctrl.inherit_holds(stopped, old)
            await self.start()
            raise
        self.ctrl.inherit_holds(stopped, kept)
        await self.start(activating, temperatures)
