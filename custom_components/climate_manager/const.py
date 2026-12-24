"""Shared identifiers."""

DOMAIN = "climate_manager"
PANEL = "climate-manager"
OUTDOOR = "outdoor_temperature_sensor"
WATER = "water_temperature_sensor"


def device_key(entry_id, key):
    return entry_id if key is None else f"{entry_id}:room:{key}"
