"""Home Assistant condition checkers and their room-local wake-up sources."""

import math
import re
from contextlib import ExitStack
from contextvars import copy_context
from copy import deepcopy
from datetime import time, timedelta
from functools import lru_cache

import probatio
from homeassistant.core import State, callback
from homeassistant.exceptions import (
    ConditionError,
    ConditionErrorMessage,
    HomeAssistantError,
)
from homeassistant.helpers import condition
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.event import (
    TrackTemplate,
    async_track_sunrise,
    async_track_sunset,
    async_track_template_result,
)
from homeassistant.helpers.template import Template
from homeassistant.helpers.trace import trace_clear
from homeassistant.util import dt as dt_util

INTERNAL = "schedule.internal"
MISSING = (None, "unknown", "unavailable")
# Wire values shared with Recorder and the panel. Non-negative values are indices.
MATCH = -1
UNAVAILABLE = -2
NO_SLOT = -3
HELD = -5
HELD_UNAVAILABLE = -6
GROUPS = {
    "and": condition.AndConditionChecker,
    "or": condition.OrConditionChecker,
    "not": condition.NotConditionChecker,
}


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
    except TypeError, ValueError, OverflowError:
        pass
    raise ValueError("Nombre ou mesure invalide")


def _list(value):
    return value if isinstance(value, list) else [value]


def _normalize(item, profiles, depth=0):
    """Adapt older domain conditions without editing saved JSON."""
    require(depth < 12, "Groupe de conditions trop profond")
    if not isinstance(item, dict):
        return
    kind = item.get("condition")
    for key in ("conditions", "and", "or", "not"):
        if key in item:
            for child in _list(item[key]):
                _normalize(child, profiles, depth + 1)
    if not isinstance(kind, str):
        return
    if (
        kind
        in (
            "switch.is_on",
            "switch.is_off",
            "light.is_on",
            "light.is_off",
            "schedule.is_on",
            "schedule.is_off",
            "calendar.is_event_active",
            "select.is_option_selected",
        )
        and "entity_id" in item
        and "target" not in item
    ):
        item["target"] = {"entity_id": item.pop("entity_id")}
        item.setdefault("options", {}).setdefault("behavior", item.pop("match", "all"))
    if kind in ("schedule.is_on", "schedule.is_off") and INTERNAL in _list(
        item.get("target", {}).get("entity_id")
    ):
        options = item.pop("options", {})
        item.update(
            condition="state",
            state=kind.removeprefix("schedule.is_"),
            entity_id=item.pop("target")["entity_id"],
            match=options.pop("behavior", "any"),
            **options,
        )
    # HA's multi-entity checker resolves all IDs in hass.states. Split a mixed
    # list into a native group so the internal member stays private.
    ids = item.get("entity_id")
    if kind == "state" and INTERNAL in _list(ids) and item.get("attribute") == "target":
        for key in _list(item.get("state")):
            if isinstance(key, str) and not key.startswith(
                ("input_select.", "input_text.")
            ):
                require(key in profiles, f"Profil de planning inconnu : {key}")
    if isinstance(ids, list) and INTERNAL in ids and len(ids) > 1:
        group = "or" if item.pop("match", "all") == "any" else "and"
        meta = {key: item.pop(key) for key in ("alias", "enabled") if key in item}
        children = [{**item, "entity_id": entity} for entity in ids]
        item.clear()
        item.update(meta, condition=group, conditions=children)


@lru_cache(maxsize=64)
def _schedule(slot):
    """Immutable, private HA state. Never register schedule.internal on the bus."""
    return State(
        INTERNAL,
        "on" if slot is not None else "off",
        {"target": slot} if slot is not None else {},
    )


class _EntityCondition(condition.ConditionChecker):
    """Call the native predicate directly for one entity, including a virtual slot."""

    def __init__(self, hass, config):
        super().__init__(hass)
        self.entity = config["entity_id"][0]
        self.attribute = config.get("attribute")
        self.state = config.get("state")
        self.duration = config.get("for")
        self.above = config.get("above")
        self.below = config.get("below")

    def evaluate(self, *, variables=None):
        state = variables["schedule"] if self.entity == INTERNAL else self.entity
        if (
            self.entity == INTERNAL
            and self.attribute == "target"
            and state.state == "off"
        ):
            # Native OR can still succeed on another branch. NOT must not turn
            # an absent profile into a match.
            raise ConditionErrorMessage("schedule", "Aucun créneau")
        if self.state is not None:
            return condition.state(
                self._hass, state, self.state, self.duration, self.attribute
            )
        return condition.async_numeric_state(
            self._hass,
            state,
            below=self.below,
            above=self.above,
            attribute=self.attribute,
        )

    _async_check = evaluate


class _Rule:
    """A rule or variant. A missing input must never become true through NOT."""

    def __init__(self):
        self.inputs = set()
        self.slot = False
        self.target = False
        self.requires_target = False
        self.checks = []
        self.tracing = False
        self.cacheable = True
        self.previous = None
        self.result = False
        # Index of the first failed top-level predicate. Do not run skipped checks.
        self.outcome = UNAVAILABLE

    def _evaluate(self, variables):
        for index, check in self.checks:
            if not check(variables=variables):
                self.outcome = index
                return False
        self.outcome = MATCH
        return True

    def _traced(self, variables):
        trace_clear()
        return self._evaluate(variables)

    def _unavailable(self, reason=UNAVAILABLE):
        self.outcome = reason
        self.previous = None
        return False

    def matches(self, get, slot):
        if self.requires_target and slot is None:
            return self._unavailable(NO_SLOT)
        states = []
        try:
            for key, attr, numeric in self.inputs:
                state = get(key)
                if state is None or state.state in MISSING:
                    return self._unavailable()
                value = state.attributes.get(attr) if attr else state.state
                if value in MISSING:
                    return self._unavailable()
                if numeric:
                    number(value)
                states.append(state)
            if self.slot:
                states.append(slot)
            if self.cacheable and self.previous == states:
                return self.result
            variables = {"schedule": _schedule(slot)} if self.slot else None
            if self.tracing:
                # A trace must not accumulate on or leak into the triggering automation.
                result = copy_context().run(self._traced, variables)
            else:
                result = self._evaluate(variables)
        except ConditionError:
            return self._unavailable(
                NO_SLOT if self.target and slot is None else UNAVAILABLE
            )
        except HomeAssistantError, ValueError, TypeError, ArithmeticError:
            return self._unavailable()
        if self.cacheable:
            self.previous = states
            self.result = result
        return result


def local_rules(room):
    """Keep condition subscriptions, holds and traces in the same order."""
    return [rule for rule in room["rules"] if rule.get("enabled", True)]


def common_rules(config, room):
    """Only subscribe to conditions affecting this room."""
    items = []
    for rule in config["common_rules"]:
        if rule.get("enabled", True) and room["id"] in rule["targets"]:
            # Editing another room's target must not reset timers or invalidate history.
            item = rule.copy()
            item.pop("profile_group", None)  # Editor grouping, not a condition.
            item["target"] = item.pop("targets")[room["id"]]
            items.append(item)
    return items


def vacation_for(config, room):
    settings = config.get("vacation")
    if not settings or room["id"] not in settings["targets"]:
        return None
    return {
        "conditions": settings["conditions"],
        "return_entity": settings["return_entity"],
        "advance": settings["advance"],
        "target": settings["targets"][room["id"]],
    }


class Conditions:
    """Prepare native checkers once, sharing the controller's indexed state listener."""

    def __init__(self):
        self.entities = set()
        self.hours = set()
        self.durations = set()
        self.time_entities = set()
        self.templates = []
        self.sun_events = set()
        self.platforms = []
        self.poll = False
        self.variants = []
        self.rules = []
        self.common = []
        self.vacation = []
        self._cleanup = ExitStack()

    def close(self):
        self._cleanup.close()

    async def prepare(self, hass, room, common=(), vacation=None):
        if vacation:
            self.entities.add(vacation["return_entity"])
        try:
            for items, dest in (
                (room["plans"][1:], self.variants),
                (common, self.common),
                (
                    [vacation] if vacation and vacation["conditions"] else [],
                    self.vacation,
                ),
                (local_rules(room), self.rules),
            ):
                for item in items:
                    raw = deepcopy(_list(item["conditions"]))
                    for entry in raw:
                        _normalize(entry, room["profiles"])
                    configs = await condition.async_validate_conditions_config(
                        hass, cv.CONDITIONS_SCHEMA(raw)
                    )
                    rule = _Rule()
                    for index, checker in enumerate(
                        await self._compile(hass, configs, rule)
                    ):
                        self._cleanup.callback(checker.async_unload)
                        if isinstance(checker, _EntityCondition):
                            rule.checks.append((index, checker.evaluate))
                        else:
                            rule.checks.append((index, checker.async_check))
                            rule.tracing = True
                    dest.append((item, rule))
        except (
            HomeAssistantError,
            probatio.Invalid,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            RecursionError,
        ) as err:
            self.close()
            raise ValueError(f"{room['name']} · condition invalide : {err}") from err

    async def _compile(self, hass, configs, rule, *, in_or=False):
        checks = []
        # Every successfully constructed subtree owns its children, including on failure.
        with ExitStack() as pending:
            for config in configs:
                if config.get("enabled") is False:
                    continue
                require(
                    config.get("enabled", True) is True,
                    "Activation de condition dynamique non prise en charge",
                )
                kind = config["condition"]
                if kind in GROUPS:
                    children = await self._compile(
                        hass, config["conditions"], rule, in_or=in_or or kind == "or"
                    )
                    checker = GROUPS[kind](hass, children)
                    await checker.async_setup()
                else:
                    checker = await self._leaf(hass, config, rule, in_or)
                pending.callback(checker.async_unload)
                checks.append(checker)
            require(checks, "Aucune condition active")
            pending.pop_all()
        return checks

    async def _leaf(self, hass, config, rule, in_or):
        kind = config["condition"]
        require(
            kind != "trigger",
            "Une pièce ne possède pas de déclencheur d’automatisation",
        )
        ids = condition.async_extract_entities(config)
        options = config.get("options", {})
        duration = config.get("for", options.get("for"))
        template = config.get("value_template")
        if kind in ("state", "numeric_state"):
            require(ids, "Entité manquante")
        if kind not in ("state", "numeric_state") or duration or template:
            rule.cacheable = False
        if kind == "time":
            self.hours.add(time.min)
            for key in ("before", "after"):
                if isinstance(bound := config.get(key), time):
                    self.hours.add(bound)
                elif isinstance(bound, str):
                    self.time_entities.add(bound)
        if kind == "sun":
            for key in ("before", "after"):
                if key in options:
                    self.sun_events.add((options[key], options.get(key + "_offset")))
        if kind == "state":
            require(
                config["state"] is not None and config["state"] != [], "État manquant"
            )
            for value in _list(config["state"]):
                if isinstance(value, str) and cv.INPUT_ENTITY_ID.match(value):
                    self.entities.add(value)
                    rule.inputs.add((value, None, False))
        if kind == "numeric_state":
            for key in ("above", "below"):
                if isinstance(bound := config.get(key), str):
                    self.entities.add(bound)
                    rule.inputs.add((bound, None, True))
                elif bound is not None:
                    number(bound)
        if duration:
            require(isinstance(duration, timedelta), "Durée fixe attendue")
            for entity in ids:
                self.durations.add((entity, duration.total_seconds()))
        if template is not None:
            if kind == "numeric_state":
                # Numeric templates receive the current entity as "state". Supply
                # that same binding while HA discovers the template dependencies.
                for entity in ids:
                    source = (
                        "{% set state = states["
                        + repr(entity)
                        + "] %}"
                        + template.template
                    )
                    self.templates.append(TrackTemplate(Template(source, hass), None))
            else:
                self.templates.append(TrackTemplate(template, None))
        if INTERNAL in ids:
            require(
                kind in ("state", "numeric_state")
                and len(ids) == 1
                and not duration
                and not template,
                "Utilisez une condition distincte pour le planning interne",
            )
            attr = config.get("attribute")
            require(attr in (None, "target"), "Attribut de planning inconnu")
            rule.slot = True
            rule.target |= attr == "target"
            rule.requires_target |= attr == "target" and not in_or
            ids.remove(INTERNAL)
        self.entities.update(ids)
        for entity in ids:
            rule.inputs.add(
                (
                    entity,
                    config.get("attribute"),
                    kind == "numeric_state" and template is None,
                )
            )
        if (
            kind in ("state", "numeric_state")
            and len(config["entity_id"]) == 1
            and template is None
        ):
            checker = _EntityCondition(hass, config)
            await checker.async_setup()
            return checker
        checker = await condition.async_from_config(hass, config)
        if kind not in ("state", "numeric_state", "template", "time", "sun"):
            # Target selectors and integration-specific options can refer to
            # devices, areas or other entities not returned by async_extract_entities.
            self.platforms.append(checker)
            if checker.needs_polling and kind != "zone":
                self.poll = True
        return checker

    def times(self, get):
        """Arm the same local boundaries as HA's before/after condition."""
        yield from self.hours
        for key in self.time_entities:
            state = get(key)
            if state is None or state.state in MISSING:
                continue
            try:
                if state.domain == "input_datetime":
                    attrs = state.attributes
                    at = time(
                        attrs.get("hour", 23),
                        attrs.get("minute", 59),
                        attrs.get("second", 59),
                    )
                elif state.domain == "time":
                    at = dt_util.parse_time(state.state)
                else:
                    stamp = dt_util.parse_datetime(state.state)
                    at = dt_util.as_local(stamp).time() if stamp else None
            except TypeError, ValueError, OverflowError:
                # The condition handles availability. Retry on the next state change.
                continue
            if at is not None:
                yield at

    async def listen(self, hass, wake):
        @callback
        def changed(*_):
            wake()

        for checker in self.platforms:
            self._cleanup.callback(await checker.async_track_changes(changed))
        if self.templates:
            tracker = async_track_template_result(hass, self.templates, changed)
            self._cleanup.callback(tracker.async_remove)
        for event, offset in self.sun_events:
            track = async_track_sunrise if event == "sunrise" else async_track_sunset
            self._cleanup.callback(track(hass, changed, offset))
