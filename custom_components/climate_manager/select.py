"""Persistent room profile override, subordinate to window protection."""

from homeassistant.components.select import DOMAIN, SelectEntity

from .const import profile_name
from .entity import ManagerEntity, setup_entities


async def async_setup_entry(hass, entry, async_add_entities):
    setup_entities(hass, entry, async_add_entities, DOMAIN, selectors)


def selectors(entry, room):
    if room:
        yield ForcedProfile(entry, room, "forced", "Profil forcé")


class ForcedProfile(ManagerEntity, SelectEntity):
    _attr_icon = "mdi:account-clock-outline"

    def read(self, ctrl, status):
        profiles = ctrl.planners[self.key].room["profiles"]
        self.choices = {"Auto": None, **{profile_name(k): k for k in profiles}}
        self._attr_options = list(self.choices)
        key = ctrl.forced.get(self.key)
        self._attr_current_option = profile_name(key) if key else "Auto"
        return self._attr_current_option, self._attr_options

    async def async_select_option(self, option):
        async with self.control() as ctrl:
            if option not in self.choices:
                raise ValueError("Profil inconnu")
            await ctrl.async_force(self.key, self.choices[option])
