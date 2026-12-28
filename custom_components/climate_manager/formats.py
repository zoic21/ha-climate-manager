"""Versions written by Climate Manager and the last published development build."""

from .conditions import require

STORAGE_VERSION = 6
YAML_VERSION = 4
API_VERSION = 6


def without_rule_resume(config):
    """Remove dev.2's rule-level Auto flag without mutating the backup."""
    require(isinstance(config, dict), "Configuration manquante")
    rules = config.get("common_rules")
    require(isinstance(rules, list), "Règles communes manquantes")
    clean = []
    for rule in rules:
        require(isinstance(rule, dict), "Règle commune invalide")
        rule = rule.copy()
        require(type(rule.pop("resume", False)) is bool, "Option de règle invalide")
        clean.append(rule)
    return {**config, "common_rules": clean}


def read_storage(state):
    version = state.get("version") if isinstance(state, dict) else None
    require(
        type(version) is int and version in (5, STORAGE_VERSION),
        "Version de stockage incompatible.",
    )
    if version == 5:
        return {
            **state,
            "version": STORAGE_VERSION,
            "config": without_rule_resume(state.get("config")),
        }
    return state
