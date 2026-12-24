"""One editable temperature per configured profile."""

from homeassistant.components.number import (
    DOMAIN,
    NumberDeviceClass,
    NumberEntity,
    NumberMode,
)
from homeassistant.const import UnitOfTemperature

from .const import profile_name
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
    _attr_native_min_value = 10
    _attr_native_max_value = 25
    _attr_native_step = 0.5
    _attr_mode = NumberMode.BOX

    def __init__(self, entry, room, profile):
        super().__init__(
            entry,
            room,
            f"temperature:{profile}",
            f"Température {profile_name(profile)}",
        )
        self.profile = profile

    def read(self, ctrl, status):
        self._attr_native_value = ctrl.planners[self.key].room["profiles"][self.profile]
        return self._attr_native_value

    async def async_set_native_value(self, value):
        async with self.control():
            await self.manager.set_temperature(self.key, self.profile, value)
