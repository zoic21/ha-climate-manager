"""Portable Climate Manager settings, independent of the command journal."""

import json

import yaml

from .conditions import Conditions, common_rules, require, vacation_for
from .formats import YAML_VERSION, upgrade_config
from .validation import validate

MAX_BYTES = 1024 * 1024


class _ConfigLoader(yaml.SafeLoader):
    """Read plain data only, without references or ambiguous mapping keys."""

    def compose_node(self, parent, index):
        event = self.peek_event()
        require(
            event.anchor is None and event.tag is None,
            "Les ancres et balises YAML ne sont pas acceptées.",
        )
        return super().compose_node(parent, index)

    def construct_mapping(self, node, deep=False):
        result = {}
        for key, value in self.construct_pairs(node, deep=deep):
            require(isinstance(key, str), "Une clé YAML doit être du texte.")
            require(key not in result, f"Clé YAML en double · {key}")
            result[key] = value
        return result


def _check_size(text):
    require(len(text.encode()) <= MAX_BYTES, "Le fichier YAML dépasse 1 Mio.")
    return text


class _RuleDumper(yaml.SafeDumper):
    """Indent condition lists and keep multi-line Home Assistant templates readable."""

    def increase_indent(self, flow=False, indentless=False):
        return super().increase_indent(flow, indentless=False)

    def represent_scalar(self, tag, value, style=None):
        return super().represent_scalar(tag, value, "|" if "\n" in value else style)


def export_rule(rule):
    text = yaml.dump(rule, Dumper=_RuleDumper, allow_unicode=True, sort_keys=False)
    return _check_size(text)


def export_yaml(config):
    """Only export the settings that can be restored by a normal save."""
    text = yaml.safe_dump(
        {"version": YAML_VERSION, "config": config}, allow_unicode=True, sort_keys=False
    )
    return _check_size(text)


def _load(text):
    try:
        data = yaml.load(_check_size(text), Loader=_ConfigLoader)
    except yaml.YAMLError as err:
        mark = getattr(err, "problem_mark", None)
        line = f" à la ligne {mark.line + 1}" if mark else ""
        raise ValueError(f"YAML invalide{line}.") from err
    except RecursionError as err:
        raise ValueError("Le fichier YAML est trop imbriqué.") from err

    # Reject YAML-only types and non-finite numbers before the WS response.
    try:
        json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
    except (TypeError, ValueError, OverflowError, RecursionError) as err:
        raise ValueError("Valeur YAML incompatible avec la configuration.") from err
    return data


def _parse(text):
    data = _load(text)
    require(
        isinstance(data, dict)
        and type(data.get("version")) is int
        and data["version"] in (4, 5, 6, YAML_VERSION),
        "Version de fichier Climate Manager incompatible.",
    )
    require(
        data.keys() == {"version", "config"},
        "Utilisez un export YAML complet de Climate Manager.",
    )
    config = data["config"]
    if data["version"] != YAML_VERSION:
        config = upgrade_config(config)
    validate(config)
    return config


async def preview(hass, text):
    """Check all rooms without starting a controller or enabling a thermostat."""
    draft = await hass.async_add_executor_job(_parse, text)
    await _check_conditions(hass, draft)
    return draft


async def preview_rule(hass, text, rooms, room_id=None):
    """Validate a single rule against unsaved profiles, without starting a controller."""
    rule = await hass.async_add_executor_job(_load, text)
    require(isinstance(rule, dict), "Une seule règle YAML est attendue.")
    local = room_id is not None
    if local:
        rooms = [room for room in rooms if room.get("id") == room_id]
        require(rooms, "Pièce inconnue")
    draft = {
        "common_rules": [] if local else [rule],
        "rooms": [{**room, "rules": [rule] if local else []} for room in rooms],
    }
    validate(draft)
    await _check_conditions(hass, draft)
    return rule


async def _check_conditions(hass, draft):
    for room in draft["rooms"]:
        checks = Conditions()
        try:
            await checks.prepare(
                hass, room, common_rules(draft, room), vacation_for(draft, room)
            )
        finally:
            checks.close()
