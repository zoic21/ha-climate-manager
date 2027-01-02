"""Local planning and command decisions with prepared HA conditions."""

from bisect import bisect_right
from collections import defaultdict
from copy import copy
from dataclasses import dataclass
from datetime import datetime, timedelta
from hashlib import sha256

from homeassistant.helpers.json import json_bytes
from homeassistant.util.hass_dict import HassKey

from .adaptive import AdaptiveTarget
from .conditions import (
    HELD,
    HELD_UNAVAILABLE,
    MATCH,
    UNAVAILABLE,
    Conditions,
    common_rules,
    vacation_for,
)
from .const import DOMAIN
from .strategy import STRATEGIES, Command, Decision, resolve, setpoint
from .thermal import HORIZON, MINUTE
from .vacation import GRACE, Trip, current_trip, return_time

CHECKS = (30, 90, 120)
RETRIES = (180, 300, 600)
RETRY_INTERVAL = 900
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
        current = self.values[idx - 1]
        # A local boundary can be skipped, or the clock can repeat earlier
        # slots before we reach it. Only search when the UTC offset changes.
        end = int(change.timestamp())
        offset = now.utcoffset()
        if datetime.fromtimestamp(end, now.tzinfo).utcoffset() != offset:
            start = int(now.timestamp())
            while end - start > 1:
                mid = (start + end) // 2
                if datetime.fromtimestamp(mid, now.tzinfo).utcoffset() == offset:
                    start = mid
                else:
                    end = mid
            jump = datetime.fromtimestamp(end, now.tzinfo)
            after, next_time, following = self.current_next(jump)
            if after != current:
                return current, jump, after
            return current, next_time, following
        return current, change, self.values[idx]


def _outcomes(items):
    codes = []
    for _, test in items:
        codes.append(test.outcome)
        if test.outcome == MATCH:
            break
    return codes


class Rules:
    """One selected rule per priority list, with an independent hold per room."""

    def __init__(self, items):
        self.items = items
        self.hold = None
        self.codes = []

    def select(self, get_state, slot, stamp, deadlines=None):
        """Previewing a slot must never start, cancel or extend a live hold."""
        preview = deadlines is None
        codes = []
        selected = hold = None
        missing = False
        for index, (rule, test) in enumerate(self.items):
            check = copy(test) if preview else test
            matched = check.matches(get_state, slot)
            code = check.outcome
            if self.hold is not None and self.hold[0] == index:
                # Keep the original deadline even after it passes while still
                # matched. A later false reading must release the rule immediately.
                due = self.hold[1]
                if not matched and stamp < due:
                    code = HELD_UNAVAILABLE if code == UNAVAILABLE else HELD
                    matched = True
                    if not preview:
                        deadlines.append(due)
                if matched:
                    hold = self.hold
            elif matched and (minutes := rule.get("min_duration")):
                hold = (index, stamp + minutes * 60)
            codes.append(code)
            if code == UNAVAILABLE and rule.get("required", False):
                missing = True
                break
            if matched:
                selected = rule
                break
        if not preview:
            self.codes, self.hold = codes, hold
        return selected, missing


class Planner:
    """Compiled dependencies and schedule for a single room."""

    def __init__(self, config, room):
        self.room = room
        self.strategy = STRATEGIES[room["strategy"]]
        self.shared = common_rules(config, room)
        self.vacation = vacation_for(config, room)
        self.trip = None
        self.return_until = None
        self.conditions = Conditions()
        self.common = Rules(self.conditions.common)
        self.local = Rules(self.conditions.rules)
        self.last_stop = None
        self.adaptive = None

    async def prepare(self, hass):
        room = self.room
        # Share observations across entry reloads, not across rooms with
        # different delays for the same sensor.
        self.contacts = hass.data.setdefault(_CONTACTS, defaultdict(Contact))
        await self.conditions.prepare(hass, room, self.shared, self.vacation)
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
        if self.shared or self.vacation:
            inputs = [self.local_definition, self.shared]
            if self.vacation:
                inputs.append(self.vacation)
            self.definition = sha256(json_bytes(inputs)).hexdigest()[:20]
        self.entities = self.conditions.entities | {
            room["climate"],
            *room["contacts"],
        }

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
                status.update(
                    error_code="contact_unavailable",
                    error=f"Contact indisponible · {name}",
                )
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
                error_code=None,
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
        if (
            self.uses_standard
            and boundary
            and (not change or boundary.timestamp() <= change.timestamp())
        ):
            future, next_slots, _ = self._plan(boundary, get_state, preview=True)
            if future != plan:
                change, following = boundary, next_slots[0]
        return plan, slot, change, following

    def _common(self, now, get_state, slot, predict, status, deadlines):
        """Vacations replace only the common-rule layer for participating rooms."""
        stamp = now.timestamp()
        self.return_until = None
        settings = self.vacation
        due = return_time(get_state(settings["return_entity"])) if settings else None
        if due is not None:
            self.trip = current_trip(
                self.trip, due, stamp, self.conditions.vacation, get_state, slot
            )
        if due is None or not self.trip or self.trip.phase == "done":
            common, missing = self.common.select(get_state, slot, stamp, deadlines)
            self.common_name = common["nom"] if common else None
            return common, missing

        self.common.hold = None
        self.common.codes = []
        if stamp >= due:
            self.return_until = due + GRACE
            deadlines.append(self.return_until)
            self.common_name = "Retour de vacances"
            return None, False

        deadlines.append(due)
        target = settings["target"]
        origin = "vacation"
        auto = settings["advance"] == "auto"
        start = due - (HORIZON if auto else settings["advance"] * MINUTE)
        if stamp < start:
            deadlines.append(start)
        elif target is not None:
            # Preview the actual arrival slot, even across midnight or another variant.
            at = datetime.fromtimestamp(due, now.tzinfo)
            arrival = self._plan(at, get_state, preview=True)[1][0]
            if arrival is not None:
                origin, target = self._return_target(
                    arrival, stamp, predict, status, deadlines
                )
        self.common_name = "Vacances" if origin == "vacation" else "Retour de vacances"
        return {"nom": self.common_name, "origin": origin, "target": target}, False

    def _return_target(self, arrival, stamp, predict, status, deadlines):
        away = self.vacation["target"]
        due = self.trip.due
        origin = "return"
        if self.vacation["advance"] == "auto":
            profiles = self.room["profiles"]
            _, target = resolve(profiles, arrival)
            _, current = resolve(profiles, away)
            if (
                predict
                and target > current
                and self._forecast(
                    predict, stamp, due, target, HORIZON, status, deadlines
                )
            ):
                origin = "preheat"
            elif self.trip.phase != "return":
                return "vacation", away
            else:
                # A warmer reading or a restart cannot send a returning room back to Vacances.
                status.pop("preheat", None)
        self.trip = Trip(due, "return")
        return origin, arrival

    def _allows_lead(self, get_state, following, due, status, *, heating):
        """Use known hold deadlines at the boundary, with current external inputs."""
        if not self.return_until or due >= self.return_until:
            common, blocked = self.common.select(get_state, following, due)
            if blocked or common:
                return False
        local, blocked = self.local.select(get_state, following, due)
        if blocked or not local:
            return not blocked
        if not heating:
            return False
        target = status["next_target"]
        future = self.strategy.decide(
            self.room["profiles"],
            "schedule",
            status["next_profile"],
            target,
            local,
            None,
        )
        return future.base_target == target

    def _preheat(self, now, get_state, predict, change, following, status, deadlines):
        """Start early only for the next scheduled rise, subject to future rules."""
        stamp = now.timestamp()
        due = change.timestamp()
        room = self.room
        limit = room.get("preheat_max", 2) * 3600
        if stamp < due - limit:
            deadlines.append(due - limit)
            return None
        if not self._allows_lead(get_state, following, due, status, heating=True):
            return None
        profile, target = status["next_profile"], status["next_target"]
        if self._forecast(predict, stamp, due, target, limit, status, deadlines):
            return Decision("preheat", profile, target, self.strategy.command(target))
        return None

    def _forecast(self, predict, stamp, due, target, limit, status, deadlines):
        deadlines.append((int(stamp) // 300 + 1) * 300)
        info = predict(self.room, stamp, due, target, limit)
        status["preheat"] = info
        if info["state"] == "planned":
            deadlines.append(info["start"])
        return info["state"] in ("ready", "active")

    def evaluate(
        self, now, get_state, forced=None, predict=None, stop=None, adapt=None
    ):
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
            "error_code": None,
            "wait_until": None,
            "contact": None,
            "window": None,
        }
        common, common_missing = self._common(
            now, get_state, slot, predict, status, deadlines
        )
        override = self._check_contacts(get_state, stamp, deadlines, status)
        if override is not None:
            self.adaptive = None
            self.local.hold = None
            self.common.hold = None
            override.publish(status)
            return status, slot, min(deadlines)

        self.closed = bool(room["contacts"] and not status["error"])
        profile, target = resolve(profiles, slot)
        source, name = "schedule", self.common_name if self.return_until else None
        floor = self.strategy.minimum
        only_minimum = slot is None
        if common and common["target"] is not None:
            only_minimum = only_minimum and common.get("minimum")
            candidate, value = resolve(profiles, common["target"])
            if common.get("minimum"):
                floor = value
            if not common.get("minimum") or target is None or value > target:
                profile, target = candidate, value
                source, name = common.get("origin", "common"), common["nom"]
        self.base = (source, target)
        if common_missing:
            self.local.hold = None
            self.local.codes = []
        else:
            match, local_missing = self.local.select(get_state, slot, stamp, deadlines)
        if common_missing or local_missing:
            self.adaptive = None
            if not status["error"]:
                status["error_code"], status["error"] = (
                    ("common_rule_unavailable", "Donnée de règle commune indisponible")
                    if common_missing
                    else ("room_rule_unavailable", "Condition de la pièce indisponible")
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
        # A manual adjustment can itself interrupt anticipation. Compare the
        # resolved schedule and rules, independently of temporary thermal leads.
        if not status["error"]:
            reference = decision
            if source in ("preheat", "return"):
                # The actual transition out of Vacances occurs at the return time.
                reference = self.strategy.decide(
                    profiles,
                    "vacation",
                    *resolve(profiles, self.vacation["target"]),
                    match,
                    forced,
                )
            self.auto_target = (
                "gap" if reference.source == "gap" else reference.base_target
            )
        # Keep the original automatic reference for manual holds. Only a
        # selected profile may move, and never below an applicable minimum.
        selected = profiles.get(decision.profile)
        if (
            adapt
            and selected
            and selected["tolerance"]
            and decision.source not in ("preheat", "return")
            and (not only_minimum or fixed_target)
        ):
            if fixed_target:
                floor = self.strategy.minimum
            elif match and match.get("minimum"):
                minimum = match.get("profil") or match["temperature"]
                floor = max(floor, resolve(profiles, minimum)[1])
            if (
                not self.adaptive
                or self.adaptive.profile != decision.profile
                or self.adaptive.base != decision.base_target
                or self.adaptive.tolerance != selected["tolerance"]
            ):
                self.adaptive = AdaptiveTarget(
                    decision.profile, decision.base_target, selected["tolerance"]
                )
            decision = self.adaptive.apply(
                decision, room, get_state(room["climate"]), floor, stamp, adapt
            )
            if self.adaptive.next_sample > stamp:
                deadlines.append(self.adaptive.next_sample)
        else:
            self.adaptive = None

        # A local minimum in a free interval is not a scheduled setpoint.
        active_target = setpoint(decision.command)
        scheduled_change = (
            change
            and slot is not None
            and next_target is not None
            and not common
            and not status["error"]
        )
        if (
            scheduled_change
            and room.get("preheat")
            and predict
            and not fixed_target
            and next_target > max(decision.base_target, active_target)
        ):
            decision = (
                self._preheat(
                    now, get_state, predict, change, following, status, deadlines
                )
                or decision
            )
        elif (
            scheduled_change
            and room.get("prestop")
            and stop
            and decision.source == "schedule"
            and not match
            and next_target < min(decision.base_target, active_target)
        ):
            window = change.timestamp() - 1800
            if stamp < window:
                deadlines.append(window)
            else:
                deadlines.append((int(stamp) // 300 + 1) * 300)
                if self._allows_lead(
                    get_state, following, change.timestamp(), status, heating=False
                ) and stop(room, stamp, change, active_target, next_target):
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


def _live_echoes(memory, now):
    """Filter independently, including older journals with a single echo."""
    if "echo" in memory:
        if now < memory["until"]:
            return [{"echo": memory["echo"], "until": memory["until"]}]
        return []
    return [item for item in memory.get("echoes", ()) if now < item["until"]]


def _echo_record(echoes):
    """Keep the original journal shape whenever one watch suffices."""
    if len(echoes) == 1:
        return echoes[0]
    return {"echoes": echoes} if echoes else {}


def _late_echo(memory, echoes, now, target=None):
    """Only sent commands have a deadline. Returning to a target cancels its watch."""
    last = memory.get("retry", memory.get("sent"))
    if last is not None and (until := last + CHECKS[-1]) > now:
        echoes = [item for item in echoes if item["echo"] != memory["order"]]
        echoes.append({"echo": memory["order"], "until": until})
    echoes = [item for item in echoes if item["echo"] != target]
    if not echoes:
        return {}, None
    return _echo_record(echoes), min(item["until"] for item in echoes)


def _next_retry(memory):
    """Skip missed attempts and never catch up in a burst after a late wake."""
    start = memory["sent"]
    last = memory.get("retry", start)
    for offset in RETRIES:
        if start + offset > last:
            return max(start + offset, last + CHECKS[-1])
    return last + RETRY_INTERVAL


def control(
    memory,
    actual,
    status,
    now,
    resume=False,
    *,
    duration="next",
    auto_target=None,
    lost_contact=False,
    queued=False,
):
    """Advance the order state machine, returning (new memory, command, wake time).

    A pending order remains open for its whole confirmation window. A late echo
    of the starting value is expected. An unrelated setpoint belongs to the user.
    """
    target = status["command"]
    # Neither a gap nor an outage leaves a reliable reference for detecting
    # user adjustments. Retire the order and retries, but keep late replies.
    echoes = _live_echoes(memory, now)
    gap = status.get("source") == "gap"
    if (gap or lost_contact) and not memory.get("manual"):
        memory, wake = _late_echo(memory, echoes, now)
        if gap or actual is None:
            return memory, None, wake
        echoes = _live_echoes(memory, now)
    if len(echoes) != len(memory.get("echoes", ())) + ("echo" in memory):
        memory = {
            k: v for k, v in memory.items() if k not in ("echo", "until", "echoes")
        }
        memory.update(_echo_record(echoes))
    old = memory.get("order")
    pending = "sent" in memory
    divergent = (
        actual is not None
        and old is not None
        and actual != old
        # A valve may already have reached the queued target by its turn.
        and not (queued and actual == target)
        and not any(actual == item["echo"] for item in echoes)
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
        memory, old, pending, echoes = {}, None, False, []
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
        if actual != target:
            status.update(
                error_code="command_unconfirmed",
                error=f"Ordre non confirmé après {CHECKS[-1]} s",
            )
            due = _next_retry(memory)
            if now < due:
                return memory, None, due
            memory = {**memory, "retry": now}
            return memory, target, _next_retry(memory)
    echo, wake = _late_echo(memory, echoes, now, target)
    if actual == target:
        return {"order": target, **echo}, None, wake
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
