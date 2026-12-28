"""Versions written by Climate Manager and conversion of existing settings."""

from .conditions import entity_id, require

STORAGE_VERSION = 8
YAML_VERSION = 6
API_VERSION = 8


def _convert_deadline(rule):
    """Keep the original AND gate as an editable HA condition."""
    entity = rule.pop("return_entity")
    if entity == "" and rule.get("enabled") is False:
        return
    require(entity_id(entity, "input_datetime"), "Entité de retour invalide")
    conditions = rule.get("conditions")
    require(
        isinstance(conditions, (dict, str, list))
        and (conditions or rule.get("enabled") is False),
        "Conditions manquantes",
    )
    before = {
        "condition": "template",
        "alias": "Avant la date de retour",
        "value_template": (
            "{% set date = '" + entity + "' %}\n"
            "{{ has_value(date) and state_attr(date, 'has_date')\n"
            "   and state_attr(date, 'has_time')\n"
            "   and state_attr(date, 'timestamp') | float(0) > now().timestamp() }}"
        ),
    }
    rule["conditions"] = [
        before,
        *(conditions if isinstance(conditions, list) else [conditions]),
    ]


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
        if "return_entity" in rule:
            _convert_deadline(rule)
        clean.append(rule)

    rooms = config.get("rooms")
    require(isinstance(rooms, list), "Pièces manquantes")
    updated = []
    for room in rooms:
        require(isinstance(room, dict), "Pièce invalide")
        room = room.copy()
        room.pop("assignments", None)
        room.pop("advance", None)
        updated.append(room)
    return {**config, "common_rules": clean, "rooms": updated}


def read_storage(state):
    version = state.get("version") if isinstance(state, dict) else None
    require(
        type(version) is int and version in (5, 6, 7, STORAGE_VERSION),
        "Version de stockage incompatible.",
    )
    if version != STORAGE_VERSION:
        return {
            **state,
            "version": STORAGE_VERSION,
            "config": upgrade_config(state.get("config")),
        }
    return state
