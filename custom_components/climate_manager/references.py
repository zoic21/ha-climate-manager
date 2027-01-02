"""Optional, on-demand entity references for Alert Manager."""

from copy import deepcopy

from homeassistant.helpers import config_validation as cv

from .conditions import INTERNAL, entity_id
from .const import OUTDOOR, PANEL, SOLAR
from .validation import validate

REGISTRY = "alert_manager.entity_references.v1"
_FIELDS = {
    "climate": "Thermostat",
    "temperature_sensor": "Température",
    "humidity_sensor": "Humidité",
}
_CONDITION_FIELDS = {"entity_id", "above", "below", "before", "after", "zone"}


def _conditions(fields, path, value, label, key=None):
    """Keep nested HA targets, bounds and templates, never names or plain states."""
    if isinstance(value, dict):
        for name, child in value.items():
            if name not in ("alias", "description", "condition", "attribute"):
                _conditions(fields, (*path, name), child, label, name)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            _conditions(fields, (*path, index), child, label, key)
    elif (
        isinstance(value, str)
        and value != INTERNAL
        and (
            (key in _CONDITION_FIELDS and entity_id(value))
            or (key == "state" and cv.INPUT_ENTITY_ID.match(value))
            or "{{" in value
            or "{%" in value
        )
    ):
        fields[path] = (label, value)


def _fields(config):
    fields = {}
    if outdoor := config.get(OUTDOOR):
        fields[(OUTDOOR,)] = ("Température extérieure", outdoor)
    if solar := config.get(SOLAR):
        fields[(SOLAR,)] = ("Rayonnement solaire", solar)
    if vacation := config.get("vacation"):
        fields[("vacation", "return_entity")] = (
            "Retour de vacances",
            vacation["return_entity"],
        )
        _conditions(
            fields, ("vacation", "conditions"), vacation["conditions"], "Vacances"
        )
    for index, rule in enumerate(config["common_rules"]):
        _conditions(
            fields,
            ("common_rules", index, "conditions"),
            rule["conditions"],
            f"Règle commune · {rule['nom']}",
        )
    for index, room in enumerate(config["rooms"]):
        path = ("rooms", index)
        name = room["name"]
        for key, label in _FIELDS.items():
            if value := room.get(key):
                fields[(*path, key)] = (f"{name} · {label}", value)
        for key, label in (
            ("temperature_sensors", "Température"),
            ("temperature_outputs", "Vanne"),
        ):
            for pos, entity in enumerate(room.get(key, [])):
                fields[(*path, key, pos)] = (f"{name} · {label} {pos + 1}", entity)
        for pos, contact in enumerate(room["contacts"]):
            fields[(*path, "contacts", pos)] = (
                f"{name} · Ouverture {pos + 1}",
                contact,
            )
        for group, title, key in (
            ("plans", "Planning", "name"),
            ("rules", "Règle", "nom"),
        ):
            for pos, item in enumerate(room[group]):
                _conditions(
                    fields,
                    (*path, group, pos, "conditions"),
                    item["conditions"],
                    f"{name} · {title} · {item[key]}",
                )
    return fields


class References:
    """Expose only configuration fields, never journal or learned data."""

    name = "Climate Manager"
    panel = PANEL
    controls_devices = True
    ignored = frozenset({INTERNAL})

    def __init__(self, manager):
        self.manager = manager

    @property
    def revision(self):
        return self.manager.revision

    def snapshot(self):
        if not self.manager.active:
            raise ValueError("Climate Manager is restarting")
        return _fields(self.manager.config)

    def prepare(self, revision, changes):
        manager = self.manager
        if not manager.active or manager.revision != revision:
            raise ValueError("replacement_preview_stale")
        fields = self.snapshot()
        original = manager.config
        candidate = deepcopy(original)
        for path, value in changes.items():
            if path not in fields:
                raise ValueError("Unknown reference")
            field = path[-2] if isinstance(path[-1], int) else path[-1]
            if field in (
                OUTDOOR,
                SOLAR,
                "temperature_sensor",
                "temperature_sensors",
                "humidity_sensor",
            ):
                kind = {SOLAR: "irradiance", "humidity_sensor": "humidity"}.get(
                    field, "temperature"
                )
                state = manager.hass.states.get(value)
                if not state or state.attributes.get("device_class") != kind:
                    raise ValueError("Incompatible sensor")
            parent = candidate
            for key in path[:-1]:
                parent = parent[key]
            parent[path[-1]] = value
        validate(candidate)

        async def save(expected, config):
            async with manager.lock:
                if not manager.active or manager.revision != expected:
                    raise ValueError("replacement_preview_stale")
                await manager.replace(expected, config)
                return manager.revision

        async def commit():
            saved = await save(revision, candidate)

            async def undo():
                await save(saved, original)

            return undo

        return commit
