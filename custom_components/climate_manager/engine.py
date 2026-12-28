"""Local planning and command decisions with prepared HA conditions."""

from bisect import bisect_right
from collections import defaultdict
from copy import copy
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256

from homeassistant.helpers.json import json_bytes
from homeassistant.util.hass_dict import HassKey

from .conditions import (
    ACTIVATING,
    DEACTIVATING,
    HELD_UNAVAILABLE,
    MATCH,
    MISSING,
    NO_RETURN,
    NO_SLOT,
    UNAVAILABLE,
    Conditions,
    common_rules,
    number,
)
from .const import DOMAIN
from .strategy import STRATEGIES, Command, Decision, resolve

CHECKS = (30, 90, 120)
CONTACT_WAIT = "Vérification des fenêtres"


@dataclass(slots=True)
class Contact:
    """Debounce each direction relative to the last confirmed state."""

    stable: str | None = "off"  # Accept an initially closed sensor immediately.
    reading: str | None = None
    due: float = 0

    def observe(self, sensor, now, delay):
        state = sensor.state if sensor and sensor.state in ("on", "off") else None
        since = sensor.last_changed.timestamp() if sensor else now
        if state != self.reading:
            # A transition can reach the bus before the deadline task runs.
            if self.reading and self.due <= since:
                self.stable = self.reading
            elif state is None and self.reading == "on" and self.stable == "off":
                # We lost sight of a possible opening. Verify either reading
                # on recovery instead of inferring a brief, known opening.
                self.stable = None
            self.reading = state
        if state:
            self.due = since + delay
            if self.due <= now:
                self.stable = state


_CONTACTS = HassKey[dict[tuple[str, str, str], Contact]](f"{DOMAIN}_contacts")


class Week:
    """A circular list of effective changes, including entries and exits from gaps."""

    def __init__(self, week):
        entries = {0: None}
        for day, slots in enumerate(week):
            for slot in slots:
                entries[day * 1440 + slot["start"]] = slot["target"]
                entries[day * 1440 + slot["end"]] = None
        entries.pop(7 * 1440, None)
        self.minutes, self.values = [], []
        previous = entries[next(reversed(entries))]
        for minute, value in entries.items():
            if value != previous:
                self.minutes.append(minute)
                self.values.append(value)
                previous = value
        self.constant = previous

    def current_next(self, now):
        """Return the raw target, next local transition and following target."""
        if not self.minutes:
            return self.constant, None, None
        minute = now.weekday() * 1440 + now.hour * 60 + now.minute
        idx = bisect_right(self.minutes, minute) % len(self.minutes)
        delta = (self.minutes[idx] - minute) % (7 * 1440)
        change = now.replace(second=0, microsecond=0) + timedelta(minutes=delta)
        # During the second occurrence of a repeated hour, use that same occurrence.
        if change.timestamp() <= now.timestamp():
            change = change.replace(fold=1)
        return self.values[idx - 1], change, self.values[idx]


def _return(state):
    if not state or state.state in MISSING:
        return 0
    attrs = state.attributes
    if not attrs.get("has_date") or not attrs.get("has_time"):
        return 0
    try:
        return number(attrs.get("timestamp"))
    except ValueError:
        return 0


def _outcomes(items):
    codes = []
    for _, test in items:
        codes.append(test.outcome)
        if test.outcome == MATCH:
            break
    return codes


class Rules:
    """One priority list. Live delays and previews are independent per room and scope."""

    def __init__(self, items):
        self.items = items
        self.delays = {}
        self.codes = []

    def select(self, get_state, slot, stamp, deadlines=None):
        """Preview the next slot with the same delays, without changing live state."""
        preview = deadlines is None
        codes, delays = [], {}
        selected = None
        missing = False
        back = None
        for index, (rule, test) in enumerate(self.items):
            date = rule.get("return_entity")
            if date and (due_back := _return(get_state(date))) <= stamp:
                codes.append(NO_RETURN)
                continue
            check = copy(test) if preview else test
            matched = check.matches(get_state, slot)
            code = check.outcome
            if code == NO_SLOT:
                # The required schedule slot has ended.
                codes.append(code)
                continue
            if rule.get("activation") or rule.get("deactivation"):
                active, due = self.delays.get(index, (False, None))
                if matched == active:
                    due = None
                else:
                    key = "activation" if matched else "deactivation"
                    if due is None:
                        due = stamp + rule.get(key, 0) * 60
                    if stamp >= due:
                        active, due = matched, None
                    else:
                        if not preview:
                            deadlines.append(due)
                        if matched:
                            code = ACTIVATING
                        elif code == UNAVAILABLE:
                            code = HELD_UNAVAILABLE
                        else:
                            code = DEACTIVATING
                delays[index] = active, due
                matched = active
            codes.append(code)
            if code == UNAVAILABLE and rule.get("required", False):
                missing = True
                break
            if matched:
                if date:
                    back = due_back
                selected = rule
                break
        if not preview:
            # Drop timers for rules hidden by a higher priority match.
            self.codes, self.delays = codes, delays
            self.missing, self.back = missing, back
        return selected


class Planner:
    """Compiled dependencies and schedule for a single room."""

    def __init__(self, config, room):
        self.room = room
        self.strategy = STRATEGIES[room["strategy"]]
        self.shared = common_rules(config, room)
        self.conditions = Conditions()
        self.common = Rules(self.conditions.common)
        self.local = Rules(self.conditions.rules)
        self.last_stop = None

    async def prepare(self, hass):
        room = self.room
        # Share observations across entry reloads, not across rooms with
        # different delays for the same sensor.
        self.contacts = hass.data.setdefault(_CONTACTS, defaultdict(Contact))
        await self.conditions.prepare(hass, room, self.shared)
        self.uses_standard = any(test.slot for _, test in self.conditions.variants)
        self.weeks = {p["name"]: Week(p["week"]) for p in room["plans"]}
        # A trace references positions in this exact set of rules, even across
        # unrelated configuration edits. Never publish templates or input states.
        definitions = [
            room["climate"],
            room["strategy"],
            [rule for rule, _ in self.conditions.rules],
            [(p["name"], p["conditions"]) for p in room["plans"]],
        ]
        self.local_definition = sha256(json_bytes(definitions)).hexdigest()[:20]
        self.definition = self.local_definition
        if self.shared:
            self.definition = sha256(
                json_bytes([self.local_definition, self.shared])
            ).hexdigest()[:20]
        self.entities = self.conditions.entities | {
            room["climate"],
            *room["contacts"],
        }
        if room.get("prestop") and room.get("temperature_sensor"):
            self.entities.add(room["temperature_sensor"])

    def explain(self):
        """Snapshot the inputs and native outcomes behind this decision."""

        key, target = resolve(self.room["profiles"], self.selected)
        return {
            "definition": self.definition,
            "standard": self.standard,
            "slot": self.selected,
            "planned": target,
            "planned_name": self.room["profiles"].get(key, {}).get("name"),
            "common": self.common.codes if self.base else [],
            "common_name": self.common_name if self.base else None,
            "closed": self.closed,
            "base": self.base,
            "variants": _outcomes(self.conditions.variants),
            "rules": self.local.codes if self.base else [],
        }

    def observe_contact(self, entity, sensor, stamp):
        key = self.room["id"], self.room["climate"], entity
        contact = self.contacts[key]
        contact.observe(sensor, stamp, self.room["delay"] * 60)
        return contact

    def _check_contacts(self, get_state, stamp, deadlines, status) -> Decision | None:
        """Track every contact, even when another one already stops heating."""
        if not self.room["contacts"]:
            return None
        opening, closing = [], []
        opened = None
        stopped = False
        for entity in self.room["contacts"]:
            sensor = get_state(entity)
            contact = self.observe_contact(entity, sensor, stamp)
            name = (sensor and sensor.attributes.get("friendly_name")) or entity
            if not contact.reading:
                status["error"] = f"Contact indisponible · {name}"
                continue
            if contact.reading != contact.stable:
                deadlines.append(contact.due)
                waits = opening if contact.reading == "on" else closing
                waits.append((contact.due, name))
                stopped |= contact.stable == "on"
            elif contact.reading == "on":
                opened = opened or name
        if opened:
            status.update(
                error=None,
                contact=f"Fenêtre ouverte · {opened}",
                window={"name": opened, "open": True},
            )
            return Decision("window", "off", command=Command(hvac_mode="off"))

        if status["error"]:
            return Decision("pending")
        if opening or closing:
            # The first confirmed opening stops heating. The last confirmed
            # closure releases it. Name the contact driving the countdown.
            until, name = min(opening) if opening else max(closing)
            direction = "Ouverture" if opening else "Fermeture"
            status.update(
                error=CONTACT_WAIT,
                wait_reason="contact",
                wait_until=until,
                contact=f"{direction} · {name}",
                window={"name": name, "open": bool(opening)},
            )
            if stopped:
                return Decision("pending", command=Command(hvac_mode="off"))
        return None

    def _plan(self, at, get_state, *, preview=False):
        """Resolve a variant without changing the live trace when previewing."""
        plan = self.room["plans"][0]["name"]
        standard = self.weeks[plan].current_next(at)
        for variant, test in self.conditions.variants:
            check = copy(test) if preview else test
            if check.matches(get_state, standard[0]):
                plan = variant["name"]
                return plan, self.weeks[plan].current_next(at), standard
        return plan, standard, standard

    def _schedule(self, now, get_state, deadlines):
        plan, slots, standard = self._plan(now, get_state)
        self.standard, boundary, _ = standard
        slot, change, following = slots
        if boundary:
            deadlines.append(boundary.timestamp())
        if change:
            deadlines.append(change.timestamp())
        # A standard boundary can switch variants even if their own slots
        # are constant. Preview only this predictable transition.
        if self.uses_standard and boundary and (not change or boundary <= change):
            future, next_slots, _ = self._plan(boundary, get_state, preview=True)
            if future != plan:
                change, following = boundary, next_slots[0]
        return plan, slot, change, following

    def _preheat(
        self,
        now,
        get_state,
        predict,
        decision,
        status,
        deadlines,
        match,
        upcoming,
        common,
    ):
        """Return the automatic reference and any temporary early setpoint."""
        room = self.room
        stamp = now.timestamp()
        change, following = upcoming
        back = self.common.back
        vacation = back is not None
        if vacation:
            due = back
        else:
            if (
                not change
                or common
                or following is None
                or decision.base_target is None
            ):
                return decision, None
            due = change.timestamp()
            # A slot inside the spring clock jump may never run at all.
            if due <= stamp or datetime.fromtimestamp(due, now.tzinfo) != change:
                return decision, None
        limit = room.get("preheat_max", 2) * 3600
        window = max(limit, room["advance"] * 3600) if vacation else limit
        if stamp < due - window:
            deadlines.append(due - window)
            return decision, None

        if not vacation and self.common.select(get_state, following, stamp):
            return decision, None
        current = decision
        if vacation:
            # Use the slot at arrival. Fixed advance is only a fallback.
            _, arrival, _ = self._plan(
                datetime.fromtimestamp(due, now.tzinfo), get_state, preview=True
            )
            following = arrival[0]
            if following is None:
                # Without an arrival target only the fixed advance can apply.
                return decision, None
            base = resolve(room["profiles"], common["target"])
            fallback_base = self.base
            self.base = (common.get("origin", "common"), base[1])
            current = self.strategy.decide(
                room["profiles"],
                self.base[0],
                *base,
                match,
                None,
                common["nom"],
            )

        profile, target = resolve(room["profiles"], following)
        if target <= current.base_target:
            return current, None
        rule = self.local.select(get_state, following, stamp)
        if rule:
            future = self.strategy.decide(
                room["profiles"], "schedule", profile, target, rule, None
            )
            if future.base_target != target:
                return current, None
        deadlines.append((int(stamp) // 300 + 1) * 300)
        info = predict(room, stamp, due, target, vacation, limit)
        status["preheat"] = info
        if info["state"] == "unavailable":
            if vacation:
                self.base = fallback_base
            return decision, None
        if info["state"] == "planned":
            deadlines.append(info["start"])
        if info["state"] in ("ready", "active"):
            return current, Decision(
                "preheat", profile, target, self.strategy.command(target)
            )
        # During a vacation the fixed fallback and the learned lead never add up.
        return current, None

    def evaluate(self, now, get_state, forced=None, predict=None, stop=None):
        """Return status, raw schedule selection and earliest necessary re-evaluation."""
        room, profiles = self.room, self.room["profiles"]
        stamp = now.timestamp()
        # The half-hour fallback also re-anchors the clock after a DST transition.
        deadlines = [(int(stamp) // 1800 + 1) * 1800]
        for hour in self.conditions.times(get_state):
            at = datetime.combine(now.date(), hour, now.tzinfo)
            if at.timestamp() <= stamp:
                at = at.replace(fold=1)
            if at.timestamp() <= stamp:
                at += timedelta(days=1)
            deadlines.append(at.timestamp())

        for entity, seconds in self.conditions.durations:
            if state := get_state(entity):
                # HA checks a strict elapsed duration.
                due = state.last_changed.timestamp() + seconds + 0.001
                if due > stamp:
                    deadlines.append(due)
        if self.conditions.poll:
            deadlines.append((int(stamp) // 60 + 1) * 60)

        plan, slot, change, following = self._schedule(now, get_state, deadlines)

        next_profile, next_target = resolve(profiles, following)
        self.selected = slot
        self.base = None
        self.auto_target = None
        self.closed = False
        status = {
            "plan": plan,
            "next": change.isoformat() if change else None,
            "next_profile": next_profile,
            "next_target": next_target,
            "strategy": room["strategy"],
            "error": None,
            "wait_until": None,
            "contact": None,
            "window": None,
        }
        common = self.common.select(get_state, slot, stamp, deadlines)
        self.common_name = common["nom"] if common else None
        override = self._check_contacts(get_state, stamp, deadlines, status)
        if override is not None:
            self.local.delays.clear()
            self.common.delays.clear()
            override.publish(status)
            return status, slot, min(deadlines)

        self.closed = bool(room["contacts"] and not status["error"])
        profile, target = resolve(profiles, slot)
        source, name = "schedule", None
        only_minimum = slot is None
        if common:
            key = common["target"]
            back = self.common.back
            if back:
                start = back - room["advance"] * 3600
                deadlines.append(start if stamp < start else back)
                if stamp >= start:
                    key, source = None, "anticipation"
            if key is not None:
                only_minimum = only_minimum and common.get("minimum")
                candidate, value = resolve(profiles, key)
                if not common.get("minimum") or target is None or value > target:
                    profile, target = candidate, value
                    source, name = common.get("origin", "common"), common["nom"]
        self.base = (source, target)
        if self.common.missing:
            # Keep the timers of higher priority common rules running.
            self.local.delays.clear()
            self.local.codes = []
        else:
            match = self.local.select(get_state, slot, stamp, deadlines)
        if self.common.missing or self.local.missing:
            status["error"] = status["error"] or (
                "Donnée de règle commune indisponible"
                if self.common.missing
                else "Condition de la pièce indisponible"
            )
            Decision("pending").publish(status)
            return status, slot, min(deadlines)
        decision = self.strategy.decide(
            profiles, source, profile, target, match, forced, name
        )
        fixed_target = forced is not None or (match and not match.get("minimum"))
        if (
            only_minimum
            and not fixed_target
            and decision.base_target is not None
            and (actual := self.strategy.reported(get_state(room["climate"])))
            and actual["hvac_mode"] == self.strategy.mode
            and actual["temperature"] > decision.base_target
        ):
            # A floor alone must never turn a free interval into a setback.
            decision = Decision("gap")
        early = None
        if room.get("preheat") and predict and not status["error"] and not fixed_target:
            decision, early = self._preheat(
                now,
                get_state,
                predict,
                decision,
                status,
                deadlines,
                match,
                (change, following),
                common,
            )
        # A manual adjustment can itself interrupt anticipation. Compare the
        # resolved schedule and rules, independently of temporary thermal leads.
        if not status["error"]:
            self.auto_target = (
                "gap" if decision.source == "gap" else decision.base_target
            )
        if early is not None:
            decision = early
        if (
            room.get("prestop")
            and stop
            and change
            and decision.source == "schedule"
            and not match
            and not status["error"]
            and not common
            and next_target is not None
            and next_target < target
            and change.timestamp() > stamp
            and datetime.fromtimestamp(change.timestamp(), now.tzinfo) == change
        ):
            window = change.timestamp() - 1800
            if stamp < window:
                deadlines.append(window)
            else:
                deadlines.append((int(stamp) // 300 + 1) * 300)
                if (
                    not self.common.select(get_state, following, stamp)
                    and not self.local.select(get_state, following, stamp)
                    and stop(room, stamp, change, target, next_target)
                ):
                    decision = Decision(
                        "prestop",
                        next_profile,
                        next_target,
                        self.strategy.command(next_target),
                    )
        decision.publish(status)
        return status, slot, min(deadlines)


def manual_hold(memory, now, duration, auto_target):
    """Keep the original start and the last reliable automatic reference on disk."""
    if duration == "next":
        baseline = memory.get("auto_target")
        if auto_target is None:
            auto_target = baseline
        elif auto_target != "gap" and baseline is not None and baseline != auto_target:
            return None, None
    else:
        auto_target = None
    since = memory.get("since", now)
    until = since + duration * 60 if isinstance(duration, int) else None
    if until is not None and now >= until:
        return None, None
    return {
        "manual": True,
        "since": since,
        "auto_target": auto_target,
    }, until


def _late_echo(memory, now):
    """Remember only a cancelled order's value and original confirmation limit."""
    if "sent" in memory:
        until = memory["sent"] + CHECKS[-1]
        if now < until:
            return {"echo": memory["order"], "until": until}
    if now < memory.get("until", 0):
        return {"echo": memory["echo"], "until": memory["until"]}
    return {}


def control(
    memory, actual, status, now, resume=False, *, duration="next", auto_target=None
):
    """Advance the order state machine, returning (new memory, command, wake time).

    A pending order remains open for its whole confirmation window. A late echo
    of the starting value is expected. An unrelated setpoint belongs to the user.
    """
    target = status["command"]
    # End the previous order, including its retries. A free interval has no
    # expected valve setting against which to detect a manual override.
    if status.get("source") == "gap" and not memory.get("manual"):
        echo = _late_echo(memory, now)
        return echo, None, echo.get("until")
    old = memory.get("order")
    pending = "sent" in memory
    watching = "until" in memory and now < memory["until"]
    divergent = (
        actual is not None
        and old is not None
        and actual != old
        and not (watching and actual == memory["echo"])
        and (
            not pending
            or actual
            not in (
                memory["before"],
                memory.get("previous"),
                memory.get("intermediate"),
            )
        )
    )
    if resume and (not pending or divergent):
        memory, old, pending = {}, None, False
    elif divergent or memory.get("manual"):
        hold, until = manual_hold(memory, now, duration, auto_target)
        if hold is not None:
            status["manual_until"] = until
            return hold, None, until
        memory = {}

    if actual is None or status["error"] or target is None:
        # Keep absolute checkpoints during contact, mode and recovery holds.
        if pending:
            for offset in CHECKS:
                if memory["sent"] + offset > now:
                    return memory, None, memory["sent"] + offset
        return memory, None, None

    if pending and old == target:
        elapsed = now - memory["sent"]
        if elapsed < CHECKS[-1]:
            step = bisect_right(CHECKS, elapsed)
            due = step > memory["step"]
            if due:
                memory = {**memory, "step": step}
            return (
                memory,
                target if due and actual != target else None,
                memory["sent"] + CHECKS[step],
            )
        if actual != target and elapsed < 1800:
            status["error"] = "Ordre non confirmé après 120 s"
            return memory, None, memory["sent"] + 1800
    echo = _late_echo(memory, now)
    if echo.get("echo") == target:
        echo = {}
    if actual == target:
        return {"order": target, **echo}, None, echo.get("until")
    return (
        {
            "order": target,
            "before": actual,
            "previous": None,
            "sent": now,
            "step": 0,
            **echo,
        },
        target,
        now + CHECKS[0],
    )
