"""Passive, per-room observations. No Home Assistant or control dependencies."""

from dataclasses import dataclass
from math import isfinite
from statistics import median

MINUTE = 60
HOUR = 3600
DAY = 24 * HOUR
HORIZON = 4 * HOUR
MAX_GAP = 45 * MINUTE
SETTLING = 30 * MINUTE
MAX_RECORDS = 120
MIN_MATCHES = 5
SERIES = {
    "cycles": {"gap", "valve_gap", "outdoor", "water", "minutes"},
    "peaks": {"gain", "lag"},
    "cooling": {"rate"},
}
MATCH_LIMITS = {"gap": 0.5, "valve_gap": 0.75, "outdoor": 5, "water": 10}


@dataclass(frozen=True, slots=True)
class Reading:
    time: float
    air: float
    target: float
    heating: bool | None
    valve: float | None = None
    outdoor: float | None = None
    water: float | None = None
    others: int | None = None

    def context(self):
        return {
            "air": self.air,
            "valve": self.valve,
            "target": self.target,
            "others": self.others,
            "gap": round(self.target - self.air, 3),
            "valve_gap": None
            if self.valve is None
            else round(self.target - self.valve, 3),
            "outdoor": self.outdoor,
            "water": self.water,
        }


def _typical(rows, field):
    values = [row[field] for row in rows if row.get(field) is not None]
    return round(median(values), 2) if values else None


def _restore(rows, required):
    """Skip incomplete records without losing the rest of the room's history."""
    if not isinstance(rows, list):
        return []
    return [
        row
        for row in rows[-MAX_RECORDS:]
        if isinstance(row, dict)
        and required <= row.keys()
        and row.get("time") is not None
        and all(
            v is None or (type(v) in (float, int) and isfinite(v)) for v in row.values()
        )
    ]


def _forecast(cycles, start):
    """Match only information available at the start, never future measurements."""
    context = start.context()
    past = [row for row in cycles if row["time"] < start.time]
    matches = []
    for row in past:
        distance = 0
        for key, width in MATCH_LIMITS.items():
            a, b = context[key], row[key]
            if a is None:
                continue
            if b is None:
                break
            # Keep inclusive thresholds at the same precision as the input probes.
            delta = round(abs(a - b), 3)
            if delta > width:
                break
            distance += delta / width
        else:
            age = (start.time - row["time"]) / (30 * DAY)
            matches.append((distance + age, row))
    nearest = [row for _, row in sorted(matches, key=lambda pair: pair[0])[:20]]
    reached = sum(row["minutes"] is not None for row in nearest)
    # Do not systematically predict success from the few cycles which finished.
    if reached < MIN_MATCHES or reached < 0.8 * len(nearest):
        return None
    return {
        "minutes": _typical(nearest, "minutes"),
        "matches": len(nearest),
        "baseline": _typical(past, "minutes"),
    }


@dataclass(slots=True)
class Rise:
    start: Reading
    prediction: dict | None
    rising: float | None = None
    delay: float | None = None
    reached: float | None = None

    def observe(self, point):
        elapsed = point.time - self.start.time
        if self.delay is None:
            if point.air < self.start.air + 0.1 - 1e-6:
                self.rising = None
            elif self.rising is None:
                self.rising = elapsed
            elif elapsed - self.rising >= 3 * MINUTE:
                self.delay = self.rising / MINUTE
        if point.air < self.start.target:
            self.reached = None
        elif self.reached is None and elapsed <= HORIZON:
            self.reached = elapsed
        if self.reached is not None:
            if elapsed - self.reached < 5 * MINUTE:
                return None
        elif elapsed < HORIZON:
            return None
        minutes = self.reached / MINUTE if self.reached is not None else None
        row = {
            **self.start.context(),
            "started": self.start.time,
            "time": point.time,
            "minutes": minutes,
            "delay": self.delay,
            "speed": (self.start.target - self.start.air) * HOUR / self.reached
            if self.reached is not None and self.reached >= 5 * MINUTE
            else None,
            "estimate": self.prediction["minutes"] if self.prediction else None,
            "error": None,
            "baseline_error": None,
        }
        if self.prediction and minutes is not None:
            row["error"] = abs(row["estimate"] - minutes)
            row["baseline_error"] = abs(self.prediction["baseline"] - minutes)
        return row


@dataclass(slots=True)
class Rest:
    """Track a possible post-heating peak, then measure cooling in hourly windows."""

    start: Reading
    after_heat: bool
    peak: Reading | None = None
    baseline: Reading | None = None

    def observe(self, point):
        if self.baseline is not None:
            elapsed = point.time - self.baseline.time
            if point.heating or elapsed < HOUR:
                return None
            first = self.baseline
            self.baseline = point
            if point.air > first.air:
                return None
            return "cooling", {
                "time": point.time,
                "rate": (first.air - point.air) * HOUR / elapsed,
                "outdoor": first.outdoor,
                "air": first.air,
            }

        elapsed = point.time - self.start.time
        if self.after_heat and not point.heating and 0 < elapsed <= SETTLING:
            best = self.peak or self.start
            self.peak = point if point.air > best.air else best
        if not point.heating and elapsed < SETTLING:
            return None
        self.baseline = point
        # A stop without a subsequent idle reading gives no evidence of zero gain.
        if self.peak is None or elapsed < 10 * MINUTE:
            return None
        return "peaks", {
            "time": point.time,
            "gain": self.peak.air - self.start.air,
            "lag": (self.peak.time - self.start.time) / MINUTE,
            "overshoot": max(0, self.peak.air - self.start.target),
        }


class RoomModel:
    """Keep only bounded completed observations. Partial cycles never span restarts."""

    def __init__(self, history=None):
        saved = history if isinstance(history, dict) else {}
        self.history = {
            key: _restore(saved.get(key), fields) for key, fields in SERIES.items()
        }
        self.interrupt()

    def interrupt(self, *, awaiting_confirmation=False):
        if not awaiting_confirmation:
            self.confirmed = None
        self.previous = None
        self.rise = None
        self.rest = None

    def _record(self, series, row):
        rows = self.history[series]
        rows.append(row)
        del rows[:-MAX_RECORDS]

    def observe(self, point):
        """Return True only when a completed observation needs persisting."""
        prior = self.confirmed
        if prior and point.time < prior.time:
            return False
        if prior and point.time - prior.time > MAX_GAP:
            self.interrupt()
        elif prior and prior.target != point.target:
            # Never measure overshoot against a new, lower setpoint.
            self.interrupt()
            if point.target > prior.target and point.target - point.air >= 0.3 - 1e-6:
                self.rise = Rise(point, _forecast(self.history["cycles"], point))

        previous = self.previous
        self.confirmed = self.previous = point
        changed = False
        if self.rise and (cycle := self.rise.observe(point)):
            self._record("cycles", cycle)
            self.rise = None
            changed = True

        # A heat-mode thermostat without hvac_action provides no evidence of rest.
        if self.rest and point.heating is not None:
            if observation := self.rest.observe(point):
                self._record(*observation)
                changed = True
        if point.heating is not False:
            self.rest = None
        elif self.rest is None:
            self.rest = Rest(point, after_heat=bool(previous and previous.heating))
        return changed

    def summary(self):
        cycles, peaks, cooling = (self.history[k] for k in SERIES)
        by_gap = [[], [], []]
        for r in cooling:
            if r.get("outdoor") is not None and r.get("air") is not None:
                gap = round(r["air"] - r["outdoor"], 3)
                by_gap[0 if gap < 10 else 1 if gap < 20 else 2].append(r)
        times = [r["minutes"] for r in cycles if r["minutes"] is not None]
        errors = [r for r in cycles if r.get("error") is not None]
        typical = median(times) if times else None
        return {
            "count": len(cycles),
            "reached": len(times),
            "minutes": round(typical, 2) if times else None,
            "spread": round(median(abs(t - typical) for t in times), 1)
            if times
            else None,
            "delay": _typical(cycles, "delay"),
            "speed": _typical(cycles, "speed"),
            "gain": _typical(peaks, "gain"),
            "lag": _typical(peaks, "lag"),
            "overshoot": _typical(peaks, "overshoot"),
            "peaks": len(peaks),
            "cooling": _typical(cooling, "rate"),
            "cooling_by_gap": [
                {"count": len(rows), "rate": _typical(rows, "rate")} for rows in by_gap
            ],
            "rests": len(cooling),
            "tested": len(errors),
            "error": _typical(errors, "error"),
            "baseline_error": _typical(errors, "baseline_error"),
            "current": self.rise.prediction if self.rise else None,
            "started": self.rise.start.time if self.rise else None,
            "recent": cycles[-6:],
        }
