"""Confirmation and fault indicators."""

from homeassistant.components.binary_sensor import (
    DOMAIN,
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .entity import ManagerEntity, setup_entities
from .learning import SIGNAL


async def async_setup_entry(hass, entry, async_add_entities):
    setup_entities(hass, entry, async_add_entities, DOMAIN, indicators)


def indicators(entry, room):
    yield Indicator(entry, room, "fault", "Défaut de pilotage")
    if room:
        yield Indicator(entry, room, "pending", "Confirmation en attente")
        yield SlowHeating(entry, room, "slow_heating", "Chauffe insuffisante")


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
                    "error": status.get("error") if self._attr_is_on else None,
                    "error_code": status.get("error_code"),
                }
        return self._attr_is_on, self.extra_state_attributes


class SlowHeating(ManagerEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    async def async_added_to_hass(self):
        await super().async_added_to_hass()
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL, self.refresh))
        self.refresh()

    def read(self, ctrl, status):
        model = self.manager.learning.models.get(self.key)
        reason = model.slow_heating if model else None
        self._attr_is_on = bool(reason)
        self._attr_extra_state_attributes = {"reason": reason}
        return reason
