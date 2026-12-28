"""Translate the 1.2 house settings once, without changing any room/profile ID."""

from .conditions import require
from .validation import load_config


def upgrade_house(document):
    """Convert only the stored settings. Keep the entire command journal intact."""
    require("config" in document, "Configuration manquante")
    old = load_config(document["config"], legacy=True)
    mode, back = old["mode_entity"], old["return_entity"]
    rooms = old["rooms"]
    rules = []

    def add(name, role, value):
        targets = {
            r["id"]: r["assignments"][role] if role else None
            for r in rooms
            if not role or r["assignments"][role] is not None
        }
        returning = role == "vacation"
        if not targets and not (back if returning else mode):
            return
        conditions = []
        if mode:
            test = {"condition": "state", "entity_id": mode, "state": value}
            conditions = [test if role else {"condition": "not", "conditions": [test]}]
        rule = {
            "nom": name,
            "conditions": conditions,
            "targets": targets,
            "required": True,
        }
        if role:
            # Preserve the source sensor used by existing dashboards and automations.
            rule["origin"] = role
        if returning:
            rule["return_entity"] = back
        if not mode or not targets or (returning and not back):
            rule["enabled"] = False
        rules.append(rule)

    add("Vacances", "vacation", "Absent")
    add("Absence", "away", "Absent")
    add("Nuit", "night", "Nuit")
    if mode:
        # Other states used to follow the clock, but never anticipate a change.
        add(
            "Autres états · planning sans anticipation",
            None,
            ["Présent", "Nuit", "Absent"],
        )

    config = {k: v for k, v in old.items() if k not in ("mode_entity", "return_entity")}
    config["common_rules"] = rules
    config["rooms"] = [
        {**r, "assignments": {"idle": r["assignments"]["idle"]}} for r in rooms
    ]
    return {**document, "config": config}


def upgrade_manual(document):
    """Retire the common-rule option without changing targets, order or holds."""
    config = document.get("config")
    require(isinstance(config, dict), "Configuration manquante")
    rules = config.get("common_rules")
    require(isinstance(rules, list), "Règles communes manquantes")
    clean = []
    for rule in rules:
        require(isinstance(rule, dict), "Règle commune invalide")
        rule = rule.copy()
        require(type(rule.pop("resume", False)) is bool, "Option de règle invalide")
        clean.append(rule)
    return {**document, "config": {**config, "common_rules": clean}}
