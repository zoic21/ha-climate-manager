"""One editable temperature per configured profile."""

from homeassistant.components.number import (
    DOMAIN,
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
)
from homeassistant.const import UnitOfTemperature

from .entity import ManagerEntity, setup_entities


async def async_setup_entry(hass, entry, async_add_entities):
    setup_entities(hass, entry, async_add_entities, DOMAIN, numbers)


def numbers(entry, room):
    if room:
        for key in room["profiles"]:
            yield ProfileTemperature(entry, room, key)


class ProfileTemperature(ManagerEntity, NumberEntity):
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_mode = NumberMode.BOX

    def __init__(self, entry, room, profile):
        super().__init__(
            entry,
            room,
            f"temperature:{profile}",
            f"Température {room['profiles'][profile]['name']}",
        )
        self.profile = profile

    def read(self, ctrl, status):
        planner = ctrl.planners[self.key]
        profile = planner.room["profiles"][self.profile]
        margin = profile["tolerance"]
        self._attr_native_min_value = planner.strategy.minimum + margin
        self._attr_native_max_value = planner.strategy.maximum - margin
        self._attr_native_step = planner.strategy.step
        self._attr_native_value = profile["temperature"]
        return self._attr_native_value, margin

    async def async_set_native_value(self, value):
        async with self.control():
            await self.manager.set_temperature(self.key, self.profile, value)
