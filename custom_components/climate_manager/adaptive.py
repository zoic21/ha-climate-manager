"""Translate a sustained weather correction into occasional valve setpoint changes."""

from dataclasses import dataclass, replace
from math import ceil

from .conditions import number
from .strategy import aligned

SAMPLE = 5 * 60
CONFIRM = 15 * 60
HOLD = 30 * 60
MARGIN = 0.10  # °C beyond the midpoint between two setpoints.


@dataclass(slots=True)
class AdaptiveTarget:
    profile: str
    base: float
    tolerance: float
    offset: float = 0
    next_sample: float = 0
    direction: int = 0
    since: float = 0
    hold_until: float = 0
    trace: dict | None = None

    def apply(self, decision, room, device, floor, stamp, estimate):
        base = self.base
        tolerance = self.tolerance
        attrs = device.attributes if device else {}
        try:
            low = number(attrs.get("min_temp", 0))
            high = number(attrs.get("max_temp", 100))
            unit = attrs.get("target_temp_step")
            if unit is not None:
                unit = number(unit)
                if not aligned(base - low, unit):
                    self.trace = {"reason": "limits"}
                    return decision
            # Use the smallest increment shared by profiles and the valve.
            step = 0.5
            while unit is not None and step <= tolerance and not aligned(step, unit):
                step += 0.5
            if step > tolerance or not low <= base <= high:
                self.trace = {"reason": "limits"}
                return decision
        except ValueError, OverflowError:
            self.trace = {"reason": "limits"}
            return decision

        lower = max(low, base - tolerance, floor)
        upper = min(high, base + tolerance)
        # A new rule or device limit takes effect immediately, even during a hold.
        if not lower <= base + self.offset <= upper or self.offset % step:
            self.offset = 0
            self.direction = 0
            self.hold_until = stamp + HOLD
            self.trace = {"reason": "reset"}

        if stamp >= self.next_sample:
            if stamp > self.next_sample + SAMPLE:
                self.direction = 0
            self.next_sample = stamp + SAMPLE
            weather = estimate(room, stamp, base)
            previous = self.offset
            gap = round(weather.offset - previous, 6)
            threshold = step / 2 + MARGIN
            direction = 0
            reason = "below"
            if abs(gap) >= threshold:
                direction = 1 if gap > 0 else -1
            candidate = base + self.offset + direction * step
            if not lower <= candidate <= upper:
                if not base - tolerance <= candidate <= base + tolerance:
                    reason = "range"
                elif candidate < floor:
                    reason = "floor"
                else:
                    reason = "valve"
                direction = 0
            if direction != self.direction:
                self.direction, self.since = direction, stamp
            due = max(self.since + CONFIRM, self.hold_until)
            if direction:
                if stamp >= due:
                    self.offset = candidate - base
                    self.hold_until = stamp + HOLD
                    self.direction = 0
                    reason = "applied"
                else:
                    reason = "hold" if due == self.hold_until else "confirm"

            # Keep the actual comparison, including the offset BEFORE the step.
            # Round only the recorded copy. Avoid spurious events from tiny changes
            # but keep both sides of the threshold distinguishable.
            digits = 6 if abs(gap) < threshold <= round(abs(gap), 2) else 2
            self.trace = {
                "cold": round(weather.cold, digits),
                "solar": round(weather.solar, digits),
                "net": round(weather.offset, digits),
                "previous": previous,
                "gap": round(gap, digits),
                "step": step,
                "threshold": threshold,
                "reason": reason,
            }
            if weather.cold_status:
                self.trace["cold_status"] = weather.cold_status
            if weather.solar_status:
                self.trace["solar_status"] = weather.solar_status
            if self.direction:
                self.trace["wait_minutes"] = ceil((due - stamp) / 60)
                self.trace["delay_minutes"] = (
                    HOLD if reason == "hold" else CONFIRM
                ) // 60
        elif self.trace and self.trace["reason"] == "limits":
            self.trace = {"reason": "waiting"}

        if not self.offset:
            return decision
        return replace(
            decision,
            command={**decision.command, "temperature": base + self.offset},
            correction_reason="Froid extérieur"
            if self.offset > 0
            else "Apport solaire",
        )
