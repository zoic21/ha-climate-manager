"""Shared identifiers."""

DOMAIN = "climate_manager"
PANEL = "climate-manager"


def device_key(entry_id, key):
    return entry_id if key is None else f"{entry_id}:room:{key}"
