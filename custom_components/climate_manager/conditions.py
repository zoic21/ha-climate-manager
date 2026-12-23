"""Validate and compile the blueprint's declarative subset. No templates or eval."""

import math
import re
from datetime import time

INTERNAL = "schedule.internal"
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
BINARY = {
    "switch.is_on": "on",
    "switch.is_off": "off",
    "light.is_on": "on",
    "light.is_off": "off",
    "schedule.is_on": "on",
    "schedule.is_off": "off",
    "calendar.is_event_active": "on",
}
COMMON = {"condition", "alias", "enabled"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def entity_id(value, domain=None):
    return (
        isinstance(value, str)
        and bool(re.fullmatch(r"[a-z][a-z0-9_]*\.[a-z0-9_]+", value))
        and (not domain or value.startswith(domain + "."))
    )


def number(value):
    """Return a finite value or raise ValueError, including for unavailable sensors."""
    try:
        if not isinstance(value, bool):
            result = float(value)
            if math.isfinite(result):
                return result
    except (TypeError, ValueError, OverflowError):
        pass
    raise ValueError("Nombre ou mesure invalide")


def _list(value):
    return value if isinstance(value, list) else [value]


def _clock(value):
    require(
        isinstance(value, str) and re.fullmatch(r"\d\d:\d\d(:\d\d)?", value),
        "Heure attendue au format HH:MM ou HH:MM:SS",
    )
    return time.fromisoformat(value)


class Conditions:
    """Compile once per config, including dependencies of currently inactive branches."""

    def __init__(self, room):
        self.entities = set()
        self.hours = set()
        self.variants = [
            (plan, self._group(plan["conditions"])) for plan in room["plans"][1:]
        ]
        self.rules = [(rule, self._group(rule["conditions"])) for rule in room["rules"]]

    def _group(self, items, op="and", depth=0):
        require(
            depth < 12 and isinstance(items, (list, dict)),
            "Groupe de conditions invalide",
        )
        tests = []
        for c in _list(items):
            require(
                isinstance(c, dict) and isinstance(c.get("enabled", True), bool),
                "Condition invalide",
            )
            if c.get("enabled") is False:
                continue
            kind = c.get("condition")
            if kind is None:
                kind = next((k for k in ("and", "or", "not") if k in c), None)
            require(isinstance(kind, str), "Type de condition manquant")
            if kind in ("and", "or", "not"):
                key = "conditions" if "condition" in c else kind
                require(c.keys() <= COMMON | {key}, "Groupe ambigu")
                test = self._group(c.get(key), kind, depth + 1)
            elif kind == "time":
                test = self._time(c)
            else:
                test = self._entities(c, kind)
            tests.append(test)
        require(tests, "Aucune condition active")

        def check(get, now):
            # A missing input invalidates the entire expression, even within OR or NOT.
            values = [test(get, now) for test in tests]
            if op == "not":
                return not any(values)
            return any(values) if op == "or" else all(values)

        return check

    def _time(self, c):
        allowed = {"weekday", "before", "after"}
        require(
            c.keys() <= COMMON | allowed and c.keys() & allowed,
            "Condition horaire invalide",
        )
        days = _list(c["weekday"]) if "weekday" in c else DAYS
        require(days and all(d in DAYS for d in days), "Jour de semaine invalide")
        start = _clock(c.get("after", "00:00"))
        end = _clock(c.get("before", "00:00"))
        self.hours.update((start, end, time.min))

        def check(get, now):
            current = now.time()
            inside = (
                start <= current < end
                if start < end
                else current >= start or current < end
            )
            return inside and DAYS[now.weekday()] in days

        return check

    def _entities(self, c, kind):
        numeric = kind == "numeric_state"
        require(
            numeric or kind in ("state", "select.is_option_selected") or kind in BINARY,
            f"Condition non prise en charge : {kind}",
        )
        fields = {"above", "below"} if numeric else {"state"}
        require(
            c.keys()
            <= COMMON
            | fields
            | {"entity_id", "target", "attribute", "match", "options", "for"},
            "Paramètre de condition non pris en charge",
        )
        target, options = c.get("target", {}), c.get("options", {})
        require(
            isinstance(target, dict)
            and target.keys() <= {"entity_id"}
            and not (target and "entity_id" in c),
            "Cible de condition invalide",
        )
        require(
            isinstance(options, dict)
            and options.keys() <= {"behavior", "option", "for"},
            "Options de condition invalides",
        )
        for duration in (options.get("for"), c.get("for")):
            require(
                not duration
                or duration == "00:00:00"
                or (isinstance(duration, dict) and not any(duration.values())),
                "Durée de condition non prise en charge",
            )
        ids = _list(c.get("entity_id", target.get("entity_id")))
        match = options.get("behavior", c.get("match", "any" if target else "all"))
        attr = c.get("attribute")
        require(attr is None or isinstance(attr, str), "Attribut de condition invalide")
        require(
            ids and all(entity_id(e) for e in ids) and match in ("all", "any"),
            "Entité ou opérateur de condition invalide",
        )
        self.entities.update(e for e in ids if e != INTERNAL)
        if numeric:
            require("above" in c or "below" in c, "Seuil manquant")
            for key in ("above", "below"):
                if key in c:
                    if entity_id(c[key]):
                        self.entities.add(c[key])
                    else:
                        number(c[key])
        else:
            expected = _list(BINARY.get(kind, options.get("option", c.get("state"))))
            require(
                expected
                and all(isinstance(v, (str, bool, int, float)) for v in expected),
                "État attendu manquant",
            )

        def check(get, now):
            def bound(key):
                v = c[key]
                return number(get(v) if entity_id(v) else v)

            values = [get(e, attr) for e in ids]
            if numeric:
                low = bound("above") if "above" in c else -math.inf
                high = bound("below") if "below" in c else math.inf
                checks = [low < number(value) < high for value in values]
            else:
                checks = [value in expected for value in values]
            return any(checks) if match == "any" else all(checks)

        return check


def matches(test, get, now):
    """The getter signals a missing entity, attribute or measurement with ValueError."""
    try:
        return test(get, now)
    except ValueError:
        return False
