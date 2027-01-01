"""Climate Manager devices and push-only entities."""

from contextlib import asynccontextmanager

from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, device_key


@callback
def setup_devices(hass, entry):
    """Create the parent before platforms load and follow room edits."""
    registry = dr.async_get(hass)
    parent = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, entry.entry_id)},
        name="Climate Manager",
        entry_type=dr.DeviceEntryType.SERVICE,
    )
    devices = {}
    controller = None

    @callback
    def sync(_changed=None):
        nonlocal controller
        manager = entry.runtime_data
        if controller is manager.ctrl:
            return
        controller = manager.ctrl
        for key in devices.keys() - manager.ctrl.planners.keys():
            registry.async_remove_device(devices.pop(key))
        for key, planner in manager.ctrl.planners.items():
            devices[key] = registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                identifiers={(DOMAIN, device_key(entry.entry_id, key))},
                name=f"Climate Manager {planner.room['name']}",
                via_device_id=parent.id,
            ).id

    entry.async_on_unload(async_dispatcher_connect(hass, DOMAIN, sync))
    sync()


@callback
def setup_entities(hass, entry, add, domain, factory):
    """Reconcile the entity list on edits, refresh values on batched decisions."""
    registry = er.async_get(hass)
    manager = entry.runtime_data
    entities = {}
    controller = None

    @callback
    def sync(changed=None):
        nonlocal controller
        new = []
        if controller is not manager.ctrl:
            controller = manager.ctrl
            wanted = set()
            for room in [None, *manager.config["rooms"]]:
                for entity in factory(entry, room):
                    uid = entity.unique_id
                    wanted.add(uid)
                    if uid not in entities:
                        entities[uid] = entity
                        new.append(entity)
                    elif entities[uid].name != entity.name:
                        # Keep the entity ID and any name chosen in HA on profile edits.
                        current = entities[uid]
                        current._attr_name = entity.name
                        current._last = None
                        if entity_id := registry.async_get_entity_id(
                            domain, DOMAIN, uid
                        ):
                            registry.async_update_entity(
                                entity_id, original_name=entity.name
                            )
            for uid in entities.keys() - wanted:
                del entities[uid]
                if entity_id := registry.async_get_entity_id(domain, DOMAIN, uid):
                    registry.async_remove(entity_id)
        for entity in entities.values():
            if changed is None or entity.key is None or entity.key in changed:
                entity.refresh()
        if new:
            add(new)

    entry.async_on_unload(async_dispatcher_connect(hass, DOMAIN, sync))
    sync()


class ManagerEntity(Entity):
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry, room, field, name):
        self.manager = entry.runtime_data
        self.key = room["id"] if room else None
        self.field = field
        device = device_key(entry.entry_id, self.key)
        self._attr_device_info = dr.DeviceInfo(identifiers={(DOMAIN, device)})
        self._attr_unique_id = f"{device}:{field}"
        self._attr_name = name
        self._last = None

    @callback
    def refresh(self):
        ctrl = self.manager.ctrl
        value = self.read(ctrl, ctrl.status.get(self.key, {}))
        if self._last != value:
            self._last = value
            if self.hass and self.entity_id:
                self.async_write_ha_state()

    def read(self, ctrl, status):
        """Set platform attributes and return the fields that affect HA state."""

    @asynccontextmanager
    async def control(self):
        """Serialize HA actions with panel saves and entry unloads."""
        async with self.manager.lock:
            ctrl = self.manager.ctrl
            if not self.manager.active or (
                self.key is not None and self.key not in ctrl.planners
            ):
                raise HomeAssistantError("Pilotage indisponible")
            try:
                yield ctrl
            except (ValueError, OSError) as exc:
                raise HomeAssistantError(str(exc)) from exc


class MeasurementEntity(ManagerEntity):
    """Update room measurements without refreshing the entire decision panel."""

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, f"{DOMAIN}_measurement_{self.key}", self.refresh
            )
        )
        self.refresh()
