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
    NO_SLOT,
    UNAVAILABLE,
    Conditions,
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


class Planner:
    """Compiled dependencies and schedule for a single room."""

    def __init__(self, config, room):
        self.room = room
        self.strategy = STRATEGIES[room["strategy"]]
        self.mode = config["mode_entity"]
        self.return_entity = config["return_entity"]
        self.conditions = Conditions()
        self.rule_codes = []
        self.rule_delays = {}
        self.last_stop = None

    async def prepare(self, hass):
        room = self.room
        # Share observations across entry reloads, not across rooms with
        # different delays for the same sensor.
        self.contacts = hass.data.setdefault(_CONTACTS, defaultdict(Contact))
        await self.conditions.prepare(hass, room)
        self.uses_standard = any(test.slot for _, test in self.conditions.variants)
        self.weeks = {p["name"]: Week(p["week"]) for p in room["plans"]}
        # A trace references positions in this exact set of rules, even across
        # unrelated configuration edits. Never publish templates or input states.
        definitions = [
            room["climate"],
            room["strategy"],
            room["rules"],
            [(p["name"], p["conditions"]) for p in room["plans"]],
        ]
        self.definition = sha256(json_bytes(definitions)).hexdigest()[:20]
        self.entities = self.conditions.entities | {
            room["climate"],
            *room["contacts"],
            self.mode,
            self.return_entity,
        } - {""}
        if room.get("prestop") and room.get("temperature_sensor"):
            self.entities.add(room["temperature_sensor"])

    def scheduled(self, slot):
        """Keep gaps empty for conditions, but give them a configurable setpoint."""
        key = self.room["assignments"]["idle"] if slot is None else slot
        return resolve(self.room["profiles"], key)

    def explain(self):
        """Snapshot native outcomes only when publishing a changed decision."""

        key, target = self.scheduled(self.selected)
        return {
            "definition": self.definition,
            "standard": self.standard,
            "slot": self.selected,
            "planned": target,
            "planned_name": self.room["profiles"].get(key, {}).get("name"),
            "present": self.present,
            "closed": self.closed,
            "base": self.base,
            "variants": _outcomes(self.conditions.variants),
            "rules": self.rule_codes if self.base else [],
        }

    def observe_contact(self, entity, sensor, stamp):
        key = self.room["id"], self.room["climate"], entity
        contact = self.contacts[key]
        contact.observe(sensor, stamp, self.room["delay"] * 60)
        return contact

    def _check_contacts(self, get_state, stamp, deadlines, status) -> Decision | None:
        """Track every contact, even when another one already stops heating."""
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

    def _rule(self, get_state, slot, stamp, deadlines=None):
        """Preview the next slot with the same delays, without changing live state."""
        preview = deadlines is None
        codes, delays = [], {}
        selected = None
        for index, (rule, test) in enumerate(self.conditions.rules):
            check = copy(test) if preview else test
            matched = check.matches(get_state, slot)
            code = check.outcome
            if code == NO_SLOT:
                # The required schedule slot has ended.
                codes.append(code)
                continue
            if rule.get("activation") or rule.get("deactivation"):
                active, due = self.rule_delays.get(index, (False, None))
                if matched == active:
                    due = None
                else:
                    key = "activation" if matched else "deactivation"
                    if due is None:
                        due = stamp + rule.get(key, 0) * 60
                    if stamp >= due:
                        active, due = matched, None
                    elif not preview:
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
            if matched:
                selected = rule
                break
        if not preview:
            # Drop timers for rules hidden by a higher priority match.
            self.rule_codes, self.rule_delays = codes, delays
        return selected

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
        back,
    ):
        """Apply an early setpoint without advancing the live slot or its rules."""
        room = self.room
        stamp = now.timestamp()
        change, following = upcoming
        vacation = back is not None
        if vacation:
            due = back
        else:
            if not change or (self.mode and not self.present):
                return decision
            due = change.timestamp()
            # A slot inside the spring clock jump may never run at all.
            if due <= stamp or datetime.fromtimestamp(due, now.tzinfo) != change:
                return decision
        limit = room.get("preheat_max", 2) * 3600
        window = max(limit, room["advance"] * 3600) if vacation else limit
        if stamp < due - window:
            deadlines.append(due - window)
            return decision

        current = decision
        if vacation:
            # Use the slot at arrival. Fixed advance is only a fallback.
            _, arrival, _ = self._plan(
                datetime.fromtimestamp(due, now.tzinfo), get_state, preview=True
            )
            following = arrival[0]
            base = self.scheduled(room["assignments"]["vacation"])
            current = self.strategy.decide(
                room["profiles"], "vacation", *base, match, None
            )

        profile, target = self.scheduled(following)
        if target <= current.base_target:
            return current
        rule = self._rule(get_state, following, stamp)
        if rule:
            future = self.strategy.decide(
                room["profiles"], "schedule", profile, target, rule, None
            )
            if future.base_target != target:
                return current
        deadlines.append((int(stamp) // 300 + 1) * 300)
        info = predict(room, stamp, due, target, vacation, limit)
        status["preheat"] = info
        if info["state"] == "unavailable":
            return decision
        if vacation:
            self.base = ("vacation", base[1])
        if info["state"] == "planned":
            deadlines.append(info["start"])
        if info["state"] in ("ready", "active"):
            return Decision("preheat", profile, target, self.strategy.command(target))
        # During a vacation the fixed fallback and the learned lead never add up.
        return current

    def evaluate(self, now, get_state, forced=None, predict=None, stop=None):
        """Return status, raw schedule selection and earliest necessary re-evaluation."""
        room, profiles = self.room, self.room["profiles"]
        assignments = room["assignments"]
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

        next_profile, next_target = (
            self.scheduled(following) if change else (None, None)
        )
        self.selected = slot
        self.present = False
        self.base = None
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
        mode = get_state(self.mode) if self.mode else None
        if self.mode and (not mode or mode.state in MISSING):
            status["error"] = "Mode maison indisponible"
        override = self._check_contacts(get_state, stamp, deadlines, status)
        if override is not None:
            self.rule_delays.clear()
            override.publish(status)
            return status, slot, min(deadlines)

        self.closed = bool(room["contacts"] and not status["error"])
        self.present = bool(mode and mode.state == "Présent")
        end = None
        key, source = slot, "schedule"
        if mode and mode.state == "Nuit":
            key, source = assignments["night"], "night"
        elif mode and mode.state == "Absent":
            key, source = assignments["away"], "away"
            back = _return(get_state(self.return_entity)) if self.return_entity else 0
            if assignments["vacation"] is not None and back > stamp:
                end = back
                start = end - room["advance"] * 3600
                if stamp < start:
                    deadlines.append(start)
                    key, source = assignments["vacation"], "vacation"
                else:
                    deadlines.append(end)
                    key, source = slot, "anticipation"

        profile, target = self.scheduled(key)
        self.base = (source, target)
        match = self._rule(get_state, slot, stamp, deadlines)
        decision = self.strategy.decide(
            profiles, source, profile, target, match, forced
        )
        if (
            room.get("preheat")
            and predict
            and not status["error"]
            and forced is None
            and (not match or match.get("minimum"))
        ):
            decision = self._preheat(
                now,
                get_state,
                predict,
                decision,
                status,
                deadlines,
                match,
                (change, following),
                end,
            )
        if (
            room.get("prestop")
            and stop
            and change
            and decision.source == "schedule"
            and not match
            and not status["error"]
            and (not self.mode or self.present)
            and next_target < target
            and change.timestamp() > stamp
            and datetime.fromtimestamp(change.timestamp(), now.tzinfo) == change
        ):
            window = change.timestamp() - 1800
            if stamp < window:
                deadlines.append(window)
            else:
                deadlines.append((int(stamp) // 300 + 1) * 300)
                if not self._rule(get_state, following, stamp) and stop(
                    room, stamp, change, target, next_target
                ):
                    decision = Decision(
                        "prestop",
                        next_profile,
                        next_target,
                        self.strategy.command(next_target),
                    )
        decision.publish(status)
        return status, slot, min(deadlines)


def control(memory, actual, status, now, resume=False):
    """Advance the order state machine, returning (new memory, command, wake time).

    A pending order remains open for its whole confirmation window. A late echo
    of the starting value is expected. An unrelated setpoint belongs to the user.
    """
    target = status["command"]
    if memory.get("manual") and not resume:
        return memory, None, None

    old = memory.get("order")
    pending = "sent" in memory
    # A → B → A before B was acknowledged. A is already reported, so no
    # replacement order was sent. Only B is a possible echo until its original deadline.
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
        memory, old, pending, watching = {}, None, False, False
    elif divergent:
        return {"manual": True}, None, None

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
    if actual == target:
        if watching and old == target:
            return memory, None, memory["until"]
        if pending and old != target and now < memory["sent"] + CHECKS[-1]:
            until = memory["sent"] + CHECKS[-1]
            return {"order": target, "echo": old, "until": until}, None, until
        return {"order": target}, None, None
    return (
        {
            "order": target,
            "before": actual,
            "previous": old if pending else None,
            "sent": now,
            "step": 0,
        },
        target,
        now + CHECKS[0],
    )
