"""Versions written by Climate Manager and conversion of existing settings."""

from .conditions import require

STORAGE_VERSION = 7
YAML_VERSION = 5
API_VERSION = 7


def upgrade_config(config):
    """Drop obsolete rule and profile options without touching the original."""
    require(isinstance(config, dict), "Configuration manquante")
    rules = config.get("common_rules")
    require(isinstance(rules, list), "Règles communes manquantes")
    clean = []
    for rule in rules:
        require(isinstance(rule, dict), "Règle commune invalide")
        rule = rule.copy()
        require(type(rule.pop("resume", False)) is bool, "Option de règle invalide")
        clean.append(rule)

    rooms = config.get("rooms")
    require(isinstance(rooms, list), "Pièces manquantes")
    updated = []
    for room in rooms:
        require(isinstance(room, dict), "Pièce invalide")
        room = room.copy()
        room.pop("assignments", None)
        updated.append(room)
    return {**config, "common_rules": clean, "rooms": updated}


def read_storage(state):
    version = state.get("version") if isinstance(state, dict) else None
    require(
        type(version) is int and version in (5, 6, STORAGE_VERSION),
        "Version de stockage incompatible.",
    )
    if version != STORAGE_VERSION:
        return {
            **state,
            "version": STORAGE_VERSION,
            "config": upgrade_config(state.get("config")),
        }
    return state
