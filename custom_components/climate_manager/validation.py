"""Validate the complete JSON document before replacing the running controller."""

import re

from .conditions import entity_id, require
from .const import OUTDOOR
from .strategy import STRATEGIES

ROOM = {
    "id",
    "name",
    "climate",
    "strategy",
    "contacts",
    "delay",
    "profiles",
    "assignments",
    "advance",
    "plans",
    "rules",
}
MEASUREMENTS = {"temperature_sensor", "humidity_sensor"}
SITUATIONS = {"idle", "night", "away", "vacation"}


def _name(value):
    return isinstance(value, str) and 0 < len(value) <= 100 and value.strip() == value


def _advance(value):
    return type(value) in (float, int) and 0 <= value <= 24 and (value * 2) % 1 == 0


def _list(value):
    require(isinstance(value, list), "Liste attendue")
    return value


def _validate_room(room, legacy):
    require(
        isinstance(room, dict)
        and room.keys()
        - MEASUREMENTS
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
    for key in MEASUREMENTS:
        require(
            room.get(key, "") == "" or entity_id(room[key], "sensor"),
            "Capteur de mesure invalide",
        )
    require(
        not room.get("temperature_sensor")
        or room["temperature_sensor"] != room.get("humidity_sensor"),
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
    require(
        type(room.get("preheat", False)) is bool
        and type(room.get("prestop", False)) is bool
        and _advance(room.get("preheat_max", 2))
        and 0.5 <= room.get("preheat_max", 2) <= 4,
        "Anticipation invalide ou avance maximale hors de 0,5 à 4 h par demi-heure",
    )
    require(_advance(room["advance"]), "Avance attendue de 0 à 24 h par demi-heure")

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
            and _name(value["name"]),
            f"Profil invalide : {key}",
        )

        name = value["name"].casefold()
        require(name not in names, "Nom de profil déjà utilisé")
        names.add(name)

    assignments = room["assignments"]
    require(
        isinstance(assignments, dict)
        and assignments.keys() == (SITUATIONS if legacy else {"idle"}),
        "Situations manquantes ou inconnues",
    )
    for situation, key in assignments.items():
        if situation == "vacation" and key is None:
            continue
        require(
            isinstance(key, str) and key in profiles,
            f"Profil inconnu pour la situation {situation}",
        )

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


def _validate_rule(rule, fields, *, enabled=True):
    require(
        isinstance(rule, dict)
        and rule.keys()
        <= fields | {"nom", "conditions", "minimum", "activation", "deactivation"}
        and _name(rule.get("nom")),
        "Règle ou nom invalide",
    )
    require(
        type(rule.get("minimum", False)) is bool
        and isinstance(rule.get("conditions"), (list, dict, str))
        and (not enabled or rule["conditions"]),
        "Minimum invalide ou conditions manquantes",
    )
    for key in ("activation", "deactivation"):
        minutes = rule.get(key, 0)
        require(
            type(minutes) is int and 0 <= minutes <= 1440,
            "Délai de règle invalide (0 à 1440 minutes entières)",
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
    require(isinstance(rule, dict), "Règle commune invalide")
    enabled = rule.get("enabled", True)
    flags = {"enabled", "required"}
    _validate_rule(
        rule,
        flags | {"targets", "return_entity", "origin", "profile_group"},
        enabled=enabled,
    )
    require(
        all(type(rule.get(k, False)) is bool for k in flags), "Option de règle invalide"
    )
    require(
        rule.get("origin") in (None, "night", "away", "vacation"), "Origine invalide"
    )
    if "return_entity" in rule:
        require(
            (
                (not enabled and rule["return_entity"] == "")
                or entity_id(rule["return_entity"], "input_datetime")
            )
            and not rule.get("minimum"),
            "Retour invalide ou incompatible avec un minimum",
        )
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
            (target is None and not rule.get("minimum") and "return_entity" not in rule)
            or (isinstance(target, str) and target in room["profiles"])
            or STRATEGIES[room["strategy"]].valid_temperature(target),
            f"{room['name']} · Cible de règle commune invalide",
        )


def load_config(config, *, legacy=False):
    """Ignore the retired optional sensor in stored settings."""
    if isinstance(config, dict) and "water_temperature_sensor" in config:
        config = config.copy()
        del config["water_temperature_sensor"]
    validate(config, legacy=legacy)
    return config


def validate(config, *, legacy=False):
    """Raise ValueError on unsafe or ambiguous settings, without mutating config."""
    fields = {"mode_entity", "return_entity"} if legacy else {"common_rules"}
    require(
        isinstance(config, dict)
        and config.keys() - {OUTDOOR, "rooms"} == fields
        and "rooms" in config,
        "Configuration incomplète ou inconnue",
    )
    if legacy:
        require(
            config["mode_entity"] == "" or entity_id(config["mode_entity"]),
            "Mode maison invalide",
        )
        require(
            config["return_entity"] == ""
            or entity_id(config["return_entity"], "input_datetime"),
            "Date de retour invalide",
        )
    require(
        config.get(OUTDOOR, "") == "" or entity_id(config[OUTDOOR], "sensor"),
        "Capteur de température extérieure invalide",
    )
    rooms, thermostats = {}, set()
    for index, room in enumerate(_list(config["rooms"]), 1):
        try:
            _validate_room(room, legacy)
            require(room["id"] not in rooms, "Identifiant déjà utilisé")
            require(
                room["climate"] not in thermostats,
                "Ce thermostat appartient déjà à une pièce",
            )
        except ValueError as exc:
            raise ValueError(f"Pièce {index} · {exc}") from exc
        rooms[room["id"]] = room
        thermostats.add(room["climate"])

    if not legacy:
        for index, rule in enumerate(_list(config["common_rules"]), 1):
            try:
                _validate_common(rule, rooms)
            except ValueError as exc:
                raise ValueError(f"Règle commune {index} · {exc}") from exc
