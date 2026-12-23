"""Recalculate on demand using the normal control path."""

from homeassistant.components.button import DOMAIN, ButtonEntity

from .entity import ManagerEntity, setup_entities


async def async_setup_entry(hass, entry, async_add_entities):
    setup_entities(hass, entry, async_add_entities, DOMAIN, buttons)


def buttons(entry, room):
    name = "Recalculer la consigne" if room else "Recalculer toutes les consignes"
    yield Recalculate(entry, room, "recalculate", name)


class Recalculate(ManagerEntity, ButtonEntity):
    _attr_icon = "mdi:refresh"

    async def async_press(self):
        async with self.control() as ctrl:
            await ctrl.async_recalculate(self.key)
