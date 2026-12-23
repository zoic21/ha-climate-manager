"""One read-only decision sensor per room."""

from homeassistant.components.sensor import SensorEntity
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .const import DOMAIN


async def async_setup_entry(hass, entry, async_add_entities):
    manager = entry.runtime_data
    registry = er.async_get(hass)
    sensors = {}

    @callback
    def sync():
        rooms = {r["id"]: r for r in manager.config["rooms"]}
        for key in sensors.keys() - rooms.keys():
            sensor = sensors.pop(key)
            entity_id = registry.async_get_entity_id("sensor", DOMAIN, sensor.unique_id)
            if entity_id:
                registry.async_remove(entity_id)
        new = []
        for key, room in rooms.items():
            if key not in sensors:
                sensors[key] = DecisionSensor(entry, room)
                new.append(sensors[key])
            else:
                sensors[key].refresh(room)
        if new:
            async_add_entities(new)

    entry.async_on_unload(async_dispatcher_connect(hass, DOMAIN, sync))
    sync()


class DecisionSensor(SensorEntity):
    """Report only decisions, not all room configuration or telemetry."""

    _attr_should_poll = False
    _attr_icon = "mdi:home-thermometer-outline"

    def __init__(self, entry, room):
        self.manager = entry.runtime_data
        self.key = room["id"]
        self._attr_name = None
        self._attr_extra_state_attributes = {}
        self._last_status = None
        self._attr_unique_id = f"{entry.entry_id}_{self.key}"
        self.refresh(room)

    @callback
    def refresh(self, room):
        status = self.manager.ctrl.status.get(self.key, {})
        name = f"Climate Manager {room['name']}"
        if name == self._attr_name and status is self._last_status:
            return
        self._last_status = status
        attributes = {**status, "simulation": room["simulation"], "room_id": self.key}
        if status:
            attributes["analysis"] = self.manager.ctrl.planners[self.key].explain()
        if name == self._attr_name and attributes == self._attr_extra_state_attributes:
            return
        self._attr_name = name
        self._attr_native_value = status.get("source") or "pending"
        self._attr_extra_state_attributes = attributes
        if self.hass and self.entity_id:
            self.async_write_ha_state()
