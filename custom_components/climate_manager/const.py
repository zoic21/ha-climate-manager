"""Shared identifiers."""

DOMAIN = "climate_manager"
PANEL = "climate-manager"

PROFILE_NAMES = {
    "home": "Confort",
    "idle": "Éco",
    "night": "Nuit",
    "away": "Absent",
    "vacances": "Vacances",
}


def profile_name(key):
    """Distinguish custom names from built-in labels and the Auto choice."""
    if key in PROFILE_NAMES:
        return PROFILE_NAMES[key]
    if key == "Auto" or key in PROFILE_NAMES.values() or key.startswith("Profil · "):
        return f"Profil · {key}"
    return key


def device_key(entry_id, key):
    return entry_id if key is None else f"{entry_id}:room:{key}"
