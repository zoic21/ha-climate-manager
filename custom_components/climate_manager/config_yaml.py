"""Portable Climate Manager settings, independent of the command journal."""

import json

import yaml

from .conditions import Conditions, require
from .validation import validate

MAX_BYTES = 1024 * 1024
VERSION = 1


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


def export_yaml(config):
    """Only export the settings that can be restored by a normal save."""
    text = yaml.safe_dump(
        {"version": VERSION, "config": config}, allow_unicode=True, sort_keys=False
    )
    return _check_size(text)


def _parse(text):
    try:
        data = yaml.load(_check_size(text), Loader=_ConfigLoader)
    except yaml.YAMLError as err:
        mark = getattr(err, "problem_mark", None)
        line = f" à la ligne {mark.line + 1}" if mark else ""
        raise ValueError(f"YAML invalide{line}.") from err
    except RecursionError as err:
        raise ValueError("Le fichier YAML est trop imbriqué.") from err

    require(
        isinstance(data, dict) and data.keys() == {"version", "config"},
        "Utilisez un export YAML complet de Climate Manager.",
    )
    require(
        type(data["version"]) is int and data["version"] == VERSION,
        "Version de fichier Climate Manager incompatible.",
    )
    # Reject YAML-only types and non-finite numbers before the WS response.
    try:
        json.dumps(data, allow_nan=False, ensure_ascii=False).encode()
    except (TypeError, ValueError, OverflowError, RecursionError) as err:
        raise ValueError("Valeur YAML incompatible avec la configuration.") from err
    validate(data["config"])
    return data["config"]


async def preview(hass, current, text):
    """Check all rooms without starting a controller or enabling a thermostat."""
    draft = await hass.async_add_executor_job(_parse, text)
    active = {(r["id"], r["climate"]) for r in current["rooms"] if not r["simulation"]}
    for room in draft["rooms"]:
        if (room["id"], room["climate"]) not in active:
            room["simulation"] = True
        checks = Conditions()
        try:
            await checks.prepare(hass, room)
        finally:
            checks.close()
    return draft
