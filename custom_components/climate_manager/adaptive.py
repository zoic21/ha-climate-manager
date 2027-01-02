"""Translate a sustained weather correction into occasional valve setpoint changes."""

from dataclasses import dataclass, replace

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
                    return decision
            # Use the smallest increment shared by profiles and the valve.
            step = 0.5
            while unit is not None and step <= tolerance and not aligned(step, unit):
                step += 0.5
            if step > tolerance or not low <= base <= high:
                return decision
        except ValueError, OverflowError:
            return decision

        lower = max(low, base - tolerance, floor)
        upper = min(high, base + tolerance)
        # A new rule or device limit takes effect immediately, even during a hold.
        if not lower <= base + self.offset <= upper or self.offset % step:
            self.offset = 0
            self.direction = 0
            self.hold_until = stamp + HOLD

        if stamp >= self.next_sample:
            if stamp > self.next_sample + SAMPLE:
                self.direction = 0
            self.next_sample = stamp + SAMPLE
            gap = round(estimate(room, stamp, base) - self.offset, 6)
            direction = 0
            if abs(gap) >= step / 2 + MARGIN:
                direction = 1 if gap > 0 else -1
            candidate = base + self.offset + direction * step
            if not lower <= candidate <= upper:
                direction = 0
            if direction != self.direction:
                self.direction, self.since = direction, stamp
            if direction and stamp >= max(self.since + CONFIRM, self.hold_until):
                self.offset = candidate - base
                self.hold_until = stamp + HOLD
                self.direction = 0

        if not self.offset:
            return decision
        return replace(
            decision,
            command={**decision.command, "temperature": base + self.offset},
            correction_reason="Froid extérieur"
            if self.offset > 0
            else "Apport solaire",
        )
