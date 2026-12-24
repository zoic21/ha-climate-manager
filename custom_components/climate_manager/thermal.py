"""Passive, per-room observations. No Home Assistant or control dependencies."""

from dataclasses import dataclass
from math import isfinite
from statistics import median

MINUTE = 60
HOUR = 3600
DAY = 24 * HOUR
HORIZON = 4 * HOUR
MAX_GAP = 45 * MINUTE
MAX_RECORDS = 120
MIN_MATCHES = 5
SERIES = ("cycles", "peaks", "cooling")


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


def _forecast(cycles, start):
    """Match only information available at the start, never future measurements."""
    context = start.context()
    matches = []
    for row in cycles:
        if row["time"] >= start.time:
            continue
        distance = 0
        for key, width in (
            ("gap", 0.5),
            ("valve_gap", 0.75),
            ("outdoor", 5),
            ("water", 10),
        ):
            a, b = context[key], row[key]
            if a is None:
                continue
            if b is None or abs(a - b) > width:
                break
            distance += abs(a - b) / width
        else:
            age = (start.time - row["time"]) / (30 * DAY)
            matches.append((distance + age, row))
    nearest = [row for _, row in sorted(matches, key=lambda pair: pair[0])[:20]]
    durations = [row["minutes"] for row in nearest if row["minutes"] is not None]
    # Do not systematically predict success from the few cycles which finished.
    if len(durations) < MIN_MATCHES or len(durations) < 0.8 * len(nearest):
        return None
    return {
        "minutes": round(median(durations), 1),
        "matches": len(nearest),
        "baseline": _typical(cycles, "minutes"),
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
            "speed": (self.start.target - self.start.air) * 60 / minutes
            if minutes and minutes >= 5
            else None,
            "estimate": self.prediction["minutes"] if self.prediction else None,
            "error": None,
            "baseline_error": None,
        }
        if self.prediction and minutes is not None:
            row["error"] = abs(row["estimate"] - minutes)
            row["baseline_error"] = abs(self.prediction["baseline"] - minutes)
        return row


class RoomModel:
    """Keep only bounded completed observations. Partial cycles never span restarts."""

    def __init__(self, history=None):
        self.history = {key: [] for key in SERIES}
        if isinstance(history, dict):
            for key, fields in {
                "cycles": ("gap", "valve_gap", "outdoor", "water", "minutes"),
                "peaks": ("gain", "lag"),
                "cooling": ("rate",),
            }.items():
                rows = history.get(key)
                if isinstance(rows, list):
                    self.history[key] = [
                        r
                        for r in rows[-MAX_RECORDS:]
                        if isinstance(r, dict)
                        and all(f in r for f in fields)
                        and all(
                            x is None or (type(x) in (float, int) and isfinite(x))
                            for x in r.values()
                        )
                        and r.get("time") is not None
                    ]
        self.interrupt()

    def interrupt(self, *, awaiting_confirmation=False):
        if not awaiting_confirmation:
            self.confirmed = None
        self.previous = None
        self.rise = None
        self.stop = self.peak = self.rest = None
        self.settling = False

    def _record(self, series, row):
        rows = self.history[series]
        rows.append(row)
        del rows[:-MAX_RECORDS]

    def observe(self, point):
        """Return True only when a completed observation needs persisting."""
        previous = self.previous
        if previous and point.time < previous.time:
            return False
        if previous and point.time - previous.time > MAX_GAP:
            self.interrupt()
            previous = None
        prior = self.confirmed
        self.confirmed = self.previous = point
        if not prior:
            return False
        changed = False
        if prior.target != point.target:
            self.rise = self.stop = self.rest = None
            if (
                point.time - prior.time <= MAX_GAP
                and point.target > prior.target
                and point.target - point.air >= 0.3 - 1e-6
            ):
                self.rise = Rise(point, _forecast(self.history["cycles"], point))
        if self.rise and (cycle := self.rise.observe(point)):
            self._record("cycles", cycle)
            self.rise = None
            changed = True

        # A heat-mode thermostat without hvac_action provides no evidence of rest.
        if point.heating is None:
            self.stop = self.rest = None
        elif point.heating:
            self.rest = None
            if self.stop:
                if point.time - self.stop.time >= 10 * MINUTE:
                    self._finish_peak(point.time)
                    changed = True
                self.stop = None
        else:
            if previous and previous.heating:
                self.stop = self.peak = point
            if self.stop:
                if (
                    point.time - self.stop.time <= 30 * MINUTE
                    and point.air > self.peak.air
                ):
                    self.peak = point
                if point.time - self.stop.time >= 30 * MINUTE:
                    self._finish_peak(point.time)
                    self.stop = None
                    self.rest = point
                    changed = True
            elif not self.rest:
                # The start of this idle period is unknown. Allow residual heat to fade.
                self.rest = point
                self.settling = True
            elif self.settling:
                if point.time - self.rest.time >= 30 * MINUTE:
                    self.rest = point
                    self.settling = False
            elif point.time - self.rest.time >= HOUR:
                rate = (
                    (self.rest.air - point.air) * HOUR / (point.time - self.rest.time)
                )
                if rate >= 0:
                    self._record(
                        "cooling",
                        {
                            "time": point.time,
                            "rate": rate,
                            "outdoor": self.rest.outdoor,
                            "air": self.rest.air,
                        },
                    )
                    changed = True
                self.rest = point
        return changed

    def _finish_peak(self, stamp):
        self._record(
            "peaks",
            {
                "time": stamp,
                "gain": self.peak.air - self.stop.air,
                "lag": (self.peak.time - self.stop.time) / MINUTE,
                "overshoot": max(0, self.peak.air - self.stop.target),
            },
        )
        self.settling = False

    def summary(self):
        cycles, peaks, cooling = (self.history[k] for k in SERIES)
        by_gap = [[], [], []]
        for r in cooling:
            if r.get("outdoor") is not None and r.get("air") is not None:
                gap = r["air"] - r["outdoor"]
                by_gap[0 if gap < 10 else 1 if gap < 20 else 2].append(r)
        times = [r["minutes"] for r in cycles if r["minutes"] is not None]
        errors = [r for r in cycles if r.get("error") is not None]
        typical = median(times) if times else None
        return {
            "count": len(cycles),
            "reached": len(times),
            "minutes": _typical(cycles, "minutes"),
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
