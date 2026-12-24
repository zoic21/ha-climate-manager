"""Local planning and command decisions with prepared HA conditions."""

from bisect import bisect_right
from datetime import datetime, timedelta
from hashlib import sha256

from homeassistant.helpers.json import json_bytes
from homeassistant.util.hass_dict import HassKey

from .conditions import MISSING, Conditions, number
from .const import DOMAIN
from .strategy import STRATEGIES, Command, Decision, resolve

CHECKS = (30, 90, 120)
CONTACT_WAIT = "Vérification des fenêtres"
_INITIAL_CLOSED = HassKey[dict[str, datetime | None]](f"{DOMAIN}_initial_closed")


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
        if test.outcome == -1:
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

    async def prepare(self, hass):
        room = self.room
        # A panel edit or entry reload must not turn a recent closure into startup.
        self.initial_closed = hass.data.setdefault(_INITIAL_CLOSED, {})
        await self.conditions.prepare(hass, room)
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
            "closed": bool(self.room["contacts"] and self.base),
            "base": self.base,
            "variants": _outcomes(self.conditions.variants),
            "rules": _outcomes(self.conditions.rules) if self.base else [],
        }

    def evaluate(self, now, get_state, forced=None):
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

        plan = room["plans"][0]
        slot, change, following = self.weeks[plan["name"]].current_next(now)
        self.standard = slot
        if change:
            deadlines.append(change.timestamp())
        for variant, test in self.conditions.variants:
            if test.matches(get_state, slot):
                plan = variant
                slot, change, following = self.weeks[plan["name"]].current_next(now)
                if change:
                    deadlines.append(change.timestamp())
                break

        next_profile, next_target = (
            self.scheduled(following) if change else (None, None)
        )
        self.selected = slot
        self.present = False
        self.base = None
        status = {
            "plan": plan["name"],
            "next": change.isoformat() if change else None,
            "next_profile": next_profile,
            "next_target": next_target,
            "strategy": room["strategy"],
            "error": None,
            "wait_until": None,
        }
        opening, closing = [], []
        for contact in room["contacts"]:
            sensor = get_state(contact)
            if not sensor or sensor.state not in ("on", "off"):
                status["error"] = f"Contact indisponible · {contact}"
                continue
            # Only the very first valid closed reading is already stable. Compare
            # timestamps so repeated evaluations and attribute updates agree.
            initial = self.initial_closed.setdefault(
                contact, sensor.last_changed if sensor.state == "off" else None
            )
            if sensor.state == "off" and sensor.last_changed == initial:
                continue
            ready = sensor.last_changed.timestamp() + room["delay"] * 60
            if ready > stamp:
                deadlines.append(ready)
                (opening if sensor.state == "on" else closing).append(ready)
            elif sensor.state == "on":
                status["error"] = None
                Decision("window", "off", command=Command(hvac_mode="off")).publish(
                    status
                )
                return status, slot, min(deadlines)

        mode = get_state(self.mode) if self.mode else None
        if self.mode and (not mode or mode.state in MISSING):
            status["error"] = status["error"] or "Mode maison indisponible"
        if not status["error"] and (opening or closing):
            # One confirmed opening stops heating. All closures must be stable to resume.
            status["error"] = CONTACT_WAIT
            status["wait_until"] = min(opening) if opening else max(closing)
        if status["error"]:
            Decision("pending").publish(status)
            return status, slot, min(deadlines)

        self.present = bool(mode and mode.state == "Présent")
        key, source = slot, "schedule"
        if mode and mode.state == "Nuit":
            key, source = assignments["night"], "night"
        elif mode and mode.state == "Absent":
            key, source = assignments["away"], "away"
            end = _return(get_state(self.return_entity)) if self.return_entity else 0
            if assignments["vacation"] is not None and end > stamp:
                start = end - room["advance"] * 3600
                if stamp < start:
                    deadlines.append(start)
                    key, source = assignments["vacation"], "vacation"
                else:
                    deadlines.append(end)
                    key, source = slot, "anticipation"

        profile, target = self.scheduled(key)
        self.base = (source, target)
        match = None
        for rule, test in self.conditions.rules:
            if test.matches(get_state, slot):
                match = rule
                break
        decision = self.strategy.decide(
            profiles, source, profile, target, match, forced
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
