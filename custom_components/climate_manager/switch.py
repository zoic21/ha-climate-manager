"""Pause the house or change a room's Auto/Manual mode."""

from homeassistant.components.switch import DOMAIN, SwitchEntity

from .entity import ManagerEntity, setup_entities


async def async_setup_entry(hass, entry, async_add_entities):
    setup_entities(hass, entry, async_add_entities, DOMAIN, switches)


def switches(entry, room):
    if room:
        yield ControlSwitch(entry, room, "auto", "Suivi automatique")
    else:
        yield ControlSwitch(entry, room, "enabled", "Pilotage global")


class ControlSwitch(ManagerEntity, SwitchEntity):
    _attr_icon = "mdi:thermostat-auto"

    def read(self, ctrl, status):
        self._attr_is_on = (
            ctrl.enabled if self.key is None else not status.get("manual")
        )
        return self._attr_is_on

    async def _set(self, enabled):
        async with self.control() as ctrl:
            if self.key is None:
                await ctrl.async_enable(enabled)
            else:
                await ctrl.async_mode(self.key, not enabled)

    async def async_turn_on(self, **kwargs):
        await self._set(True)

    async def async_turn_off(self, **kwargs):
        await self._set(False)
