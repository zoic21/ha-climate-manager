"""Preview a local Thermostat blueprint export without altering its sources."""

import json
from copy import deepcopy
from datetime import time

import yaml
from homeassistant.exceptions import HomeAssistantError

from .conditions import INTERNAL, Conditions, entity_id
from .validation import PROFILES, validate

DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
LABELS = {"Confort": "home", "Éco": "idle", "Nuit": "night", "Absent": "away"}
DEFAULTS = {"home": 20.5, "idle": 19, "night": 19, "away": 18.5}
INPUTS = {
    "thermostat",
    "mode_maison",
    "schedule",
    "profiles_entity",
    "retour_vacances",
    "dernier_ordre",
    "regles_piece",
    "capteurs_ouverture",
    "delai_capteur_ouverture",
    *(f"temperature_{key}" for key in PROFILES),
}


def _parse(text):
    """Read plain data only. Do not resolve HA secrets, includes or aliases."""
    try:
        if any(
            isinstance(t, (yaml.tokens.AliasToken, yaml.tokens.AnchorToken))
            for t in yaml.scan(text)
        ):
            raise ValueError("Développez les ancres YAML avant l’import.")
        data = yaml.safe_load(text)
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list) or not data:
            raise ValueError("Collez une automatisation Thermostat ou une liste.")
        result = []
        for row in data:
            bp = row["use_blueprint"]
            if bp["path"] != "loic/thermostat.yaml":
                raise ValueError("Seul le blueprint loic/thermostat.yaml est accepté.")
            inputs = bp["input"]
            if not isinstance(inputs, dict) or not inputs.keys() <= INPUTS:
                raise ValueError("Paramètres du blueprint non reconnus.")
            if not entity_id(inputs["thermostat"], "climate") or not entity_id(
                inputs["schedule"], "schedule"
            ):
                raise ValueError("Thermostat ou planning invalide.")
            result.append(inputs)
        json.dumps(result, allow_nan=False)
        return result
    except (yaml.YAMLError, KeyError, TypeError, RecursionError) as err:
        raise ValueError(
            "Export YAML incomplet ou illisible. Vérifiez le chemin, les entités et les horaires entre guillemets."
        ) from err


def _minutes(value):
    if value in ("24:00", "24:00:00", time.max):
        return 1440
    if isinstance(value, str):
        value = time.fromisoformat(value)
    if value == time.max:
        return 1440
    if not isinstance(value, time) or value.second or value.microsecond:
        raise ValueError("Le planning doit utiliser des minutes entières.")
    return value.hour * 60 + value.minute


def _week(data, warnings, name):
    week = []
    for day in DAYS:
        slots = []
        for raw in data[day]:
            target = (raw.get("data") or {}).get("target")
            if target == 5 or (
                target not in PROFILES and type(target) not in (int, float)
            ):
                warnings.append(
                    f"{name} · {day} · cible absente ou inconnue, reprise en Éco."
                )
                target = "idle"
            slots.append(
                {
                    "start": _minutes(raw["from"]),
                    "end": _minutes(raw["to"]),
                    "target": target,
                }
            )
        week.append(slots)
    return week


def _conditions(data, schedule):
    """Redirect tests on this room's former schedule, including nested groups."""
    if isinstance(data, list):
        return [_conditions(item, schedule) for item in data]
    if isinstance(data, dict):
        return {
            k: _conditions(v, schedule)
            if k in {"entity_id", "conditions", "target", "and", "or", "not"}
            else v
            for k, v in data.items()
        }
    return INTERNAL if data == schedule else data


def _profiles(hass, row, warnings):
    profiles = {
        key: row.get(f"temperature_{key}", default) for key, default in DEFAULTS.items()
    }
    values = {}
    if source := row.get("profiles_entity"):
        if not entity_id(source, "input_text"):
            raise ValueError("Assistant de profils invalide.")
        state = hass.states.get(source)
        try:
            values = json.loads(state.state) if state else None
            if not isinstance(values, dict):
                raise TypeError
        except ValueError, TypeError:
            warnings.append(
                f"{source} illisible. Les valeurs de secours du blueprint seront utilisées."
            )
            values = {}
    for key in (*DEFAULTS, "vacances"):
        if key in values:
            temp = values[key]
            if type(temp) in (float, int) and 10 <= temp <= 25 and (temp * 2) % 1 == 0:
                profiles[key] = temp
            else:
                warnings.append(f"{row['thermostat']} · valeur ignorée pour {key}.")
    advance = values.get("avance_h", 0)
    if type(advance) not in (int, float) or not 0 <= advance <= 24 or (advance * 2) % 1:
        warnings.append(f"{row['thermostat']} · avance invalide, désactivée.")
        advance = 0
    return profiles, advance


async def preview(hass, config, text):
    rows = await hass.async_add_executor_job(_parse, text)
    draft = deepcopy(config)
    warnings = []
    for row in rows:
        mode = row["mode_maison"]
        date = row.get("retour_vacances", "input_datetime.maison_retour_vacances")
        if draft["rooms"] and (mode, date) != (
            draft["mode_entity"],
            draft["return_entity"],
        ):
            raise ValueError(
                "Les pièces doivent partager le même mode maison et la même date de retour."
            )
        draft.update(mode_entity=mode, return_entity=date)
        climate = row["thermostat"]
        schedule = row["schedule"]
        name = climate.split(".")[1].replace("_", " ").capitalize()
        if state := hass.states.get(climate):
            name = state.name
        profiles, advance = _profiles(hass, row, warnings)
        rules = row.get("regles_piece", [])
        for rule in rules:
            rule["conditions"] = _conditions(rule["conditions"], schedule)
            if label := rule.get("profil"):
                rule["profil"] = LABELS.get(label, label)
        try:
            result = await hass.services.async_call(
                "schedule",
                "get_schedule",
                {"entity_id": schedule},
                blocking=True,
                return_response=True,
            )
            week = _week(result[schedule], warnings, name)
        except (HomeAssistantError, KeyError, TypeError, AttributeError) as err:
            raise ValueError(
                f"Lecture impossible du planning {schedule}. Vérifiez sa disponibilité et ses plages."
            ) from err
        draft["rooms"].append(
            {
                "id": climate.split(".")[1][:64],
                "name": name,
                "climate": climate,
                "simulation": True,
                "profiles": profiles,
                "advance": advance,
                "contacts": row.get("capteurs_ouverture", []),
                "delay": row.get("delai_capteur_ouverture", 2),
                "plans": [{"name": "Standard", "conditions": [], "week": week}],
                "rules": rules,
            }
        )
    validate(draft)
    for room in draft["rooms"][len(config["rooms"]) :]:
        checks = Conditions()
        try:
            await checks.prepare(hass, room)
        finally:
            checks.close()
    return {"config": draft, "warnings": warnings}
