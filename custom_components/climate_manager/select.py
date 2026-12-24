"""Persistent room profile override, subordinate to window protection."""

from homeassistant.components.select import DOMAIN, SelectEntity

from .entity import ManagerEntity, setup_entities


async def async_setup_entry(hass, entry, async_add_entities):
    setup_entities(hass, entry, async_add_entities, DOMAIN, selectors)


def selectors(entry, room):
    if room:
        yield ForcedProfile(entry, room, "forced", "Profil forcé")


def option(name):
    """Keep the Auto action distinct, even if a profile is called Auto."""
    return (
        f"Profil · {name}" if name == "Auto" or name.startswith("Profil · ") else name
    )


class ForcedProfile(ManagerEntity, SelectEntity):
    _attr_icon = "mdi:account-clock-outline"

    def read(self, ctrl, status):
        profiles = ctrl.planners[self.key].room["profiles"]
        self.choices = {
            "Auto": None,
            **{option(v["name"]): k for k, v in profiles.items()},
        }
        self._attr_options = list(self.choices)
        key = ctrl.forced.get(self.key)
        self._attr_current_option = option(profiles[key]["name"]) if key else "Auto"
        return self._attr_current_option, self._attr_options

    async def async_select_option(self, option):
        async with self.control() as ctrl:
            if option not in self.choices:
                raise ValueError("Profil inconnu")
            await ctrl.async_force(self.key, self.choices[option])
