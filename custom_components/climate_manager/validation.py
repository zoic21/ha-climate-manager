"""Validate the complete JSON document before replacing the running controller."""

import re

from .conditions import entity_id, require
from .const import OUTDOOR, SOLAR
from .measurements import MEASUREMENT_FIELDS, SINGLE_SENSORS, probes
from .strategy import STRATEGIES

ROOM = {
    "id",
    "name",
    "climate",
    "strategy",
    "contacts",
    "delay",
    "profiles",
    "plans",
    "rules",
}


def _name(value):
    return isinstance(value, str) and 0 < len(value) <= 100 and value.strip() == value


def _list(value):
    require(isinstance(value, list), "Liste attendue")
    return value


def _validate_room(room):
    require(
        isinstance(room, dict)
        and room.keys()
        - MEASUREMENT_FIELDS
        - {"preheat", "preheat_max", "prestop", "manual_duration"}
        == ROOM,
        "Champs de pièce manquants ou inconnus",
    )
    require(
        isinstance(room["id"], str) and re.fullmatch(r"[a-z0-9_]{1,64}", room["id"]),
        "Identifiant de pièce invalide",
    )
    require(_name(room["name"]), "Nom de pièce invalide")
    require(entity_id(room["climate"], "climate"), "Thermostat invalide")
    for key in SINGLE_SENSORS:
        require(
            room.get(key, "") == "" or entity_id(room[key], "sensor"),
            "Capteur de mesure invalide",
        )
    require(
        not ("temperature_sensors" in room and room.get("temperature_sensor")),
        "Utilisez une seule liste de sondes de température",
    )
    sensors = _list(probes(room))
    require(
        all(entity_id(sensor, "sensor") for sensor in sensors)
        and len(sensors) == len(set(sensors)),
        "Sondes de température invalides ou dupliquées",
    )
    if "temperature_max_age" in room:
        age = room["temperature_max_age"]
        require(
            type(age) is int and 1 <= age <= 1440,
            "Âge maximal attendu de 1 à 1 440 minutes",
        )
    outputs = _list(room.get("temperature_outputs", []))
    require(
        all(entity_id(output, "number") for output in outputs)
        and len(outputs) == len(set(outputs)),
        "Entrées de température invalides ou dupliquées",
    )
    transmit = room.get("send_temperature", False)
    require(
        type(transmit) is bool and (not transmit or (sensors and outputs)),
        "Sélectionnez au moins une sonde et une entrée de vanne",
    )
    require(
        room.get("humidity_sensor") not in sensors,
        "Choisissez deux capteurs distincts pour la température et l’humidité",
    )
    duration = room.get("manual_duration", "next")
    require(
        duration in ("next", "indefinite")
        or (type(duration) is int and 1 <= duration < 2**53),
        "Durée manuelle invalide, choisissez une durée en minutes entières positives",
    )
    contacts = _list(room["contacts"])
    require(
        all(entity_id(c, "binary_sensor") for c in contacts)
        and len(contacts) == len(set(contacts)),
        "Contacts invalides ou dupliqués",
    )
    require(
        type(room["delay"]) is int and 0 <= room["delay"] <= 60,
        "Délai attendu de 0 à 60 min",
    )
    maximum = room.get("preheat_max", 2)
    require(
        type(room.get("preheat", False)) is bool
        and type(room.get("prestop", False)) is bool
        and type(maximum) in (float, int)
        and 0.5 <= maximum <= 4
        and (maximum * 2) % 1 == 0,
        "Anticipation invalide ou avance maximale hors de 0,5 à 4 h par demi-heure",
    )

    require(
        isinstance(room["strategy"], str) and room["strategy"] in STRATEGIES,
        "Stratégie de pilotage inconnue",
    )
    strategy = STRATEGIES[room["strategy"]]
    profiles = room["profiles"]
    require(
        isinstance(profiles, dict) and profiles,
        "Au moins un profil est nécessaire",
    )
    names = set()
    for key, value in profiles.items():
        require(
            _name(key)
            and key not in {"fixed", "off", "__proto__", "constructor", "prototype"}
            and strategy.valid_profile(value)
            and _name(value["name"])
            and (
                "icon" not in value
                or (
                    isinstance(value["icon"], str)
                    and re.fullmatch(
                        r"[a-z0-9_-]{1,48}:[a-zA-Z0-9_.-]{1,128}", value["icon"]
                    )
                )
            )
            and (
                "color" not in value
                or (
                    isinstance(value["color"], str)
                    and re.fullmatch(r"#[a-fA-F0-9]{6}", value["color"])
                )
            ),
            f"Profil invalide : {key}",
        )

        name = value["name"].casefold()
        require(name not in names, "Nom de profil déjà utilisé")
        names.add(name)

    require(_list(room["plans"]), "Planning principal manquant")
    names = set()
    for pos, plan in enumerate(room["plans"]):
        require(
            isinstance(plan, dict) and plan.keys() == {"name", "conditions", "week"},
            "Planning invalide",
        )
        name = plan["name"]
        require(
            _name(name) and name not in names, "Nom de planning invalide ou dupliqué"
        )
        names.add(name)
        require(
            bool(_list(plan["conditions"])) == (pos > 0),
            "Seuls les plannings secondaires ont des conditions",
        )
        require(len(_list(plan["week"])) == 7, "Une semaine doit compter sept jours")
        for blocks in plan["week"]:
            previous = 0
            for block in _list(blocks):
                require(
                    isinstance(block, dict)
                    and block.keys() == {"start", "end", "target"},
                    "Créneau invalide",
                )
                start, end, target = block["start"], block["end"], block["target"]
                require(
                    type(start) is int
                    and type(end) is int
                    and previous <= start < end <= 1440,
                    "Créneaux hors plage, non triés ou en conflit",
                )
                require(
                    (isinstance(target, str) and target in profiles)
                    or strategy.valid_temperature(target),
                    "Cible de créneau invalide",
                )
                previous = end

    for rule in _list(room["rules"]):
        _validate_rule(rule, {"profil", "temperature"})
        profile = rule.get("profil")
        if profile in ("", None):
            require(
                strategy.valid_temperature(rule.get("temperature")),
                "Température fixe de règle invalide",
            )
        else:
            require(
                isinstance(profile, str) and profile in profiles,
                "Profil de règle inconnu",
            )


def _validate_rule(rule, fields):
    require(
        isinstance(rule, dict)
        and rule.keys()
        <= fields
        | {
            "nom",
            "conditions",
            "minimum",
            "min_duration",
            "enabled",
            "required",
        }
        and _name(rule.get("nom")),
        "Règle ou nom invalide",
    )
    require(
        all(
            type(rule.get(key, False)) is bool
            for key in ("enabled", "required", "minimum")
        )
        and isinstance(rule.get("conditions"), (list, dict, str))
        and (not rule.get("enabled", True) or rule["conditions"]),
        "Option de règle invalide ou conditions manquantes",
    )
    minutes = rule.get("min_duration", 0)
    require(
        type(minutes) is int and 0 <= minutes <= 1440,
        "Durée minimale invalide (0 à 1440 minutes entières)",
    )


def _validate_profile_group(group, rooms, targets):
    """Check editor membership without treating an absent profile as a target."""
    require(
        isinstance(group, dict)
        and group.keys() == {"profile", "rooms"}
        and (group["profile"] is None or _name(group["profile"])),
        "Profil commun invalide",
    )
    members = _list(group["rooms"])
    require(
        all(isinstance(key, str) and key in rooms for key in members)
        and len(members) == len(set(members)),
        "Pièce inconnue ou dupliquée dans le profil commun",
    )
    # None explicitly suspends anticipation. An absent key skips the rule.
    missing = object()
    for key in members:
        expected = None
        if group["profile"] is not None:
            profiles = rooms[key]["profiles"]
            name = group["profile"].lower()
            expected = next(
                (pid for pid, p in profiles.items() if p["name"].lower() == name),
                missing,
            )
        require(targets.get(key, missing) == expected, "Profil commun incohérent")
    return members


def _validate_common(rule, rooms):
    _validate_rule(rule, {"targets", "origin", "profile_group"})
    require(
        rule.get("origin") in (None, "night", "away", "vacation"), "Origine invalide"
    )
    _validate_targets(rule, rooms)


def _validate_targets(rule, rooms):
    enabled = rule.get("enabled", True)
    targets = rule.get("targets")
    require(isinstance(targets, dict), "Cibles de règle commune invalides")
    members = (
        _validate_profile_group(rule["profile_group"], rooms, targets)
        if "profile_group" in rule
        else []
    )
    require(targets or members or not enabled, "Choisissez au moins une pièce")
    for key, target in targets.items():
        require(key in rooms, "Pièce inconnue")
        room = rooms[key]
        require(
            (target is None and not rule.get("minimum"))
            or (isinstance(target, str) and target in room["profiles"])
            or STRATEGIES[room["strategy"]].valid_temperature(target),
            f"{room['name']} · Cible de règle commune invalide",
        )


def _validate_vacation(settings, rooms):
    require(
        isinstance(settings, dict)
        and settings.keys() - {"profile_group"}
        == {"return_entity", "advance", "conditions", "targets"}
        and entity_id(settings.get("return_entity"), "input_datetime")
        and isinstance(settings["conditions"], list),
        "Réglages de vacances invalides",
    )
    advance = settings["advance"]
    require(
        advance == "auto" or (type(advance) is int and 0 <= advance <= 1440),
        "Anticipation du retour invalide (automatique ou 0 à 1 440 minutes)",
    )
    _validate_targets(settings, rooms)


def validate(config):
    """Raise ValueError on unsafe or ambiguous settings, without mutating config."""
    require(
        isinstance(config, dict)
        and config.keys() - {OUTDOOR, SOLAR, "vacation"} == {"common_rules", "rooms"},
        "Configuration incomplète ou inconnue",
    )
    require(
        config.get(OUTDOOR, "") == "" or entity_id(config[OUTDOOR], "sensor"),
        "Capteur de température extérieure invalide",
    )
    require(
        config.get(SOLAR, "") == "" or entity_id(config[SOLAR], "sensor"),
        "Capteur de rayonnement solaire invalide",
    )
    rooms, thermostats, outputs = {}, set(), set()
    for index, room in enumerate(_list(config["rooms"]), 1):
        try:
            _validate_room(room)
            if room.get("send_temperature"):
                require(
                    outputs.isdisjoint(room["temperature_outputs"]),
                    "Cette entrée de vanne appartient déjà à une pièce",
                )
                outputs.update(room["temperature_outputs"])
            require(room["id"] not in rooms, "Identifiant déjà utilisé")
            require(
                room["climate"] not in thermostats,
                "Ce thermostat appartient déjà à une pièce",
            )
        except ValueError as exc:
            raise ValueError(f"Pièce {index} · {exc}") from exc
        rooms[room["id"]] = room
        thermostats.add(room["climate"])

    for index, rule in enumerate(_list(config["common_rules"]), 1):
        try:
            _validate_common(rule, rooms)
        except ValueError as exc:
            raise ValueError(f"Règle commune {index} · {exc}") from exc

    if "vacation" in config:
        _validate_vacation(config["vacation"], rooms)
