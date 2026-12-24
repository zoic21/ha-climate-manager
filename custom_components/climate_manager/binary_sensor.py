"""Confirmation and fault indicators."""

from homeassistant.components.binary_sensor import (
    DOMAIN,
    BinarySensorDeviceClass,
    BinarySensorEntity,
)

from .entity import ManagerEntity, setup_entities


async def async_setup_entry(hass, entry, async_add_entities):
    setup_entities(hass, entry, async_add_entities, DOMAIN, indicators)


def indicators(entry, room):
    yield Indicator(entry, room, "fault", "Défaut de pilotage")
    if room:
        yield Indicator(entry, room, "pending", "Confirmation en attente")


class Indicator(ManagerEntity, BinarySensorEntity):
    def __init__(self, entry, room, field, name):
        super().__init__(entry, room, field, name)
        if field == "fault":
            self._attr_device_class = BinarySensorDeviceClass.PROBLEM
        else:
            self._attr_icon = "mdi:clock-outline"

    def read(self, ctrl, status):
        if self.key is None:
            self._attr_is_on = any(s["fault"] for s in ctrl.status.values())
        else:
            self._attr_is_on = bool(status.get(self.field))
            if self.field == "fault":
                self._attr_extra_state_attributes = {
                    "error": status.get("error") if self._attr_is_on else None
                }
        return self._attr_is_on, self.extra_state_attributes
