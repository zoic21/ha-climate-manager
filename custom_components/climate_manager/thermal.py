"""Passive, per-room observations. No Home Assistant or control dependencies."""

from dataclasses import dataclass, field, replace
from math import ceil, floor, isfinite
from statistics import median

MINUTE = 60
HOUR = 3600
DAY = 24 * HOUR
HORIZON = 4 * HOUR
MAX_GAP = 45 * MINUTE
SETTLING = 30 * MINUTE
MAX_RECORDS = 120
HALF_LIFE = 30 * DAY
MIN_MATCHES = 5
CONFIRMATION = 5 * MINUTE
CHECKPOINT = 15 * MINUTE
MIN_COVERAGE = 10 * MINUTE
MIN_PARTIAL_DURATION = 15 * MINUTE
MIN_PARTIAL_HEAT = 10 * MINUTE
MIN_PARTIAL_GAIN = 0.5
MIN_RISE = 0.3
SERIES = {
    "cycles": {"gap", "valve_gap", "outdoor", "water", "minutes"},
    "peaks": {"gain", "lag"},
    "cooling": {"rate"},
    "partials": {"started", "air", "end_air", "target", "speed", "heating_minutes"},
}
ROOM_LIMITS = {"gap": 0.5, "valve_gap": 0.75, "outdoor": 5}
START_LIMITS = {**ROOM_LIMITS, "water": 10}
REVIEW_LIMITS = {**ROOM_LIMITS, "delta_15": 5, "others_15": 1}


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
    air_time: float | None = None

    @property
    def observed(self):
        return self.air_time if self.air_time is not None else self.time

    def context(self):
        return {
            "air": self.air,
            "valve": self.valve,
            "target": self.target,
            "others": self.others,
            **_gaps(self.target, self.air, self.valve),
            "outdoor": self.outdoor,
            "water": self.water,
        }


def _gaps(target, air, valve):
    return {
        "gap": round(target - air, 3),
        "valve_gap": None if valve is None else round(target - valve, 3),
    }


def _typical(rows, field):
    values = [row[field] for row in rows if row.get(field) is not None]
    return round(median(values), 2) if values else None


def _recent(samples):
    """Weighted median of (time, value) pairs. Relative weights halve every 30 days."""
    newest = max(time for time, _ in samples)
    ranked = sorted(
        (value, 2 ** ((time - newest) / HALF_LIFE)) for time, value in samples
    )
    half = sum(weight for _, weight in ranked) / 2
    for i, (value, weight) in enumerate(ranked):
        half -= weight
        if half == 0 and i + 1 < len(ranked):
            return (value + ranked[i + 1][0]) / 2
        if half <= 0:
            return value


def _loss_rate(rows, point):
    """Hourly cooling for the current indoor/outdoor difference."""
    if point is None or point.outdoor is None:
        return None
    samples = []
    for row in rows:
        if row.get("air") is None or row.get("outdoor") is None or row["rate"] is None:
            continue
        gap = row["air"] - row["outdoor"]
        if gap >= 5 and row["rate"] >= 0:
            samples.append((row["time"], row["rate"] / gap))
    if len(samples) >= MIN_MATCHES:
        return _recent(samples) * max(0, point.air - point.outdoor)
    return None


def _restore(rows, required):
    """Skip incomplete records without losing the rest of the room's history."""
    if not isinstance(rows, list):
        return []

    def valid_levels(row):
        if "levels" not in row:
            return True
        levels = row["levels"]
        air, target = row.get("air"), row.get("target")
        if not isinstance(levels, dict) or air is None or target is None:
            return False
        try:
            return all(
                air < float(level) < target
                and float(level) % 0.5 == 0
                and type(minutes) in (float, int)
                and 0 < minutes <= HORIZON / MINUTE
                for level, minutes in levels.items()
            )
        except ValueError, TypeError:
            return False

    return [
        row
        for row in rows[-MAX_RECORDS:]
        if isinstance(row, dict)
        and required <= row.keys()
        and row.get("time") is not None
        and all(
            v is None or (type(v) in (float, int) and isfinite(v))
            for k, v in row.items()
            if k != "levels"
        )
        and valid_levels(row)
    ]


def _for_target(row, target):
    """Select one duration per physical cycle, including for a lower target."""
    # Very old records only have a gap. Keep their original comparison.
    if row.get("target", target) == target:
        return None if "end_air" in row else row
    if "levels" not in row or target >= row["target"]:
        return None
    gaps = _gaps(target, row["air"], row.get("valve"))
    if gaps["gap"] < MIN_RISE:
        return None
    minutes = row["levels"].get(f"{target:.1f}")
    # Only a four-hour timeout had a full opportunity to reach a missing level.
    if minutes is None and ("end_air" in row or row["minutes"] is not None):
        return None
    return {**row, **gaps, "minutes": minutes}


def _forecast(history, start, early=None):
    """Compare like windows. Never use final cycle averages to predict duration."""
    context = start.context()
    past = [
        sample
        for row in history["cycles"] + history["partials"]
        if row["time"] < start.time
        and (sample := _for_target(row, start.target)) is not None
    ]
    limits = START_LIMITS
    if early is not None:
        context.update(early)
        limits = REVIEW_LIMITS
        past = [
            row
            for row in past
            if row.get("reported_15") == early["reported_15"]
            and row.get("gain_15") is not None
            and row.get("gap") is not None
            and row["gap"] > row["gain_15"]
            and (row["minutes"] is None or row["minutes"] > CHECKPOINT / MINUTE)
        ]
    matches = []
    for row in past:
        distance = 0
        for key, width in limits.items():
            a, b = context[key], row.get(key)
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
            age = (start.time - row["time"]) / HALF_LIFE
            matches.append((distance + age, row))
    matches.sort(key=lambda pair: pair[0])
    nearest = [row for _, row in matches[:20]]
    return _estimate(nearest, past, context)


def _estimate(nearest, past, context):
    """Estimate a total duration and typical error band from independent cycles."""
    durations = []
    for row in nearest:
        minutes = row["minutes"]
        if minutes is None:
            continue
        if "gain_15" in context:
            # Adjust only the time still to run, limiting extrapolation.
            ratio = (context["gap"] - context["gain_15"]) / (
                row["gap"] - row["gain_15"]
            )
            checkpoint = CHECKPOINT / MINUTE
            minutes = checkpoint + (minutes - checkpoint) * min(1.5, max(0.5, ratio))
        durations.append((row["time"], minutes))
    # Do not systematically predict success from the few cycles which finished.
    if len(durations) < MIN_MATCHES or len(durations) < 0.8 * len(nearest):
        return None
    minutes = _recent(durations)
    if not 0 < minutes <= HORIZON / MINUTE:
        return None
    spread = _recent([(time, abs(value - minutes)) for time, value in durations])
    confidence = "medium"
    if spread > minutes * 0.25 or len(durations) < 0.9 * len(nearest):
        confidence = "low"
    elif len(durations) >= 10 and spread <= minutes * 0.1:
        confidence = "high"
    return {
        "minutes": round(minutes, 2),
        "matches": len(nearest),
        "baseline": _typical(past, "minutes"),
        "confidence": confidence,
        "spread": round(spread, 2),
    }


@dataclass(slots=True)
class HeatWindow:
    """Integrate the last known states over time, regardless of report frequency."""

    reported: bool = False
    seconds: float = 0
    water_seconds: float = 0
    water_sum: float = 0
    delta_sum: float = 0
    others_seconds: float = 0
    others_sum: float = 0

    def add(self, reading, seconds):
        if seconds <= 0 or (self.reported and reading.heating is not True):
            return
        self.seconds += seconds
        water, others = reading.water, reading.others
        if water is not None:
            self.water_seconds += seconds
            self.water_sum += seconds * water
            self.delta_sum += seconds * (water - reading.air)
        if others is not None:
            self.others_seconds += seconds
            self.others_sum += seconds * others

    def summary(self):
        def mean(total, seconds):
            return round(total / seconds, 2) if seconds else None

        return {
            "heating_minutes": round(self.seconds / MINUTE, 2)
            if self.reported
            else None,
            "water_minutes": round(self.water_seconds / MINUTE, 2),
            "water_mean": mean(self.water_sum, self.water_seconds),
            "water_delta": mean(self.delta_sum, self.water_seconds),
            "others_mean": mean(self.others_sum, self.others_seconds),
        }


@dataclass(slots=True)
class Rise:
    start: Reading
    prediction: dict | None
    rising: float | None = None
    delay: float | None = None
    reached: float | None = None
    heat: HeatWindow = field(default_factory=HeatWindow)
    at_target: dict | None = None
    cutoff_air: float | None = None
    progress: dict | None = None
    pending: dict[float, tuple[float, float]] = field(default_factory=dict)
    levels: dict[str, float] = field(default_factory=dict)
    early: dict = field(default_factory=dict)
    revised: dict | None = None
    last_air_time: float = field(init=False)

    def __post_init__(self):
        self.last_air_time = self.start.time

    def _track_levels(self, previous, point, observed):
        """Only observations up to the cutoff can train a timed-out rise."""
        cutoff = self.start.time + HORIZON
        # Close late timers with the last known air, exactly as at four hours.
        if point.time > cutoff and self.reached is None:
            point = replace(previous, time=cutoff)
        for level, (seen, minutes) in list(self.pending.items()):
            if point.air < level:
                del self.pending[level]
            elif point.time - seen >= CONFIRMATION:
                self.levels[f"{level:.1f}"] = minutes
                del self.pending[level]

        # Interpolate only inside a rising interval. The actual setpoint
        # already has its own confirmation and must never be duplicated.
        first = floor(max(previous.air, self.start.air) * 2) + 1
        last = floor(min(point.air, self.start.target) * 2)
        for half in range(first, last + 1):
            level = half / 2
            if (
                level >= self.start.target
                or round(level - self.start.air, 3) < MIN_RISE
                or f"{level:.1f}" in self.levels
            ):
                continue
            fraction = (level - previous.air) / (point.air - previous.air)
            elapsed = observed - self.start.time
            if observed - self.last_air_time <= MAX_GAP:
                elapsed -= (1 - fraction) * (observed - self.last_air_time)
            if elapsed > 0:
                self.pending[level] = (point.time, elapsed / MINUTE)

    def _integrate(self, previous, point):
        """Split the interval at 15 min and at the four-hour timeout."""
        end = min(point.time, self.start.time + HORIZON)
        checkpoint = self.start.time + CHECKPOINT
        start = previous.time
        if previous.heating is not None and not self.heat.reported:
            # Do not mix an unknown activity period with confirmed heating.
            self.heat = HeatWindow(reported=True)
        if start < checkpoint <= end:
            self.heat.add(previous, checkpoint - start)
            self._checkpoint()
            start = checkpoint
        self.heat.add(previous, end - start)

    def _checkpoint(self):
        # No water sensor is fine. A mostly idle window cannot train heating.
        if (
            self.heat.seconds < MIN_COVERAGE
            or 0 < self.heat.water_seconds < MIN_COVERAGE
        ):
            return
        stats = self.heat.summary()
        self.early = {
            "reported_15": int(self.heat.reported),
            "delta_15": stats["water_delta"],
            "others_15": stats["others_mean"]
            if self.heat.others_seconds >= MIN_COVERAGE
            else None,
        }

    def _review(self, previous, point, observed, history):
        # Wait for an air reading bracketing the checkpoint. A timer or a
        # water update is not evidence that the room stayed at the same temperature.
        checkpoint = self.start.time + CHECKPOINT
        if (
            not self.early
            or not self.last_air_time < checkpoint <= observed
            or observed - self.last_air_time > MAX_GAP
        ):
            return
        fraction = (checkpoint - self.last_air_time) / (observed - self.last_air_time)
        air = previous.air + fraction * (point.air - previous.air)
        self.early["gain_15"] = round(air - self.start.air, 3)
        # A late sample can train future forecasts, but must not backdate one.
        elapsed = point.time - self.start.time
        if point.air >= self.start.target or elapsed > CHECKPOINT + 5 * MINUTE:
            return
        estimate = _forecast(history, self.start, self.early)
        if estimate and estimate["minutes"] * MINUTE > elapsed:
            self.revised = estimate

    def _measure(self, elapsed, air) -> dict | str:
        """Use the same evidence for live, interrupted and timed-out rises."""
        gain = round(air - self.start.air, 3)
        if gain < MIN_PARTIAL_GAIN:
            return "low_gain"
        if elapsed < MIN_PARTIAL_DURATION:
            return "short_cycle"
        if not self.heat.reported or self.heat.seconds < MIN_PARTIAL_HEAT:
            return "insufficient_heat"
        return {
            "gain": gain,
            "speed": gain * HOUR / elapsed,
            "elapsed_minutes": elapsed / MINUTE,
        }

    def live_heat(self):
        stats = self.at_target or self.heat.summary()
        if not self.progress:
            return stats
        return {
            **stats,
            **self.progress,
            "speed": round(self.progress["speed"], 2),
            "levels": self.levels.copy(),
        }

    def observe(self, previous, point, history):
        elapsed = point.time - self.start.time
        if previous is not None:
            self._integrate(previous, point)
            observed = max(self.last_air_time, point.observed)
            self._review(previous, point, observed, history)
            self._track_levels(previous, point, observed)
            self.last_air_time = observed
        # A scheduled drop can itself be the first event confirming five
        # minutes at the old target. Its order relative to a timer must not matter.
        held = (
            self.reached is not None
            and elapsed - self.reached >= CONFIRMATION
            and point.air >= self.start.target
        )
        dropped = point.target < self.start.target and not held
        # Confirmation can run past four hours. Keep the last temperature
        # known at the cutoff, even if confirmation subsequently fails.
        if elapsed >= HORIZON and self.cutoff_air is None:
            self.cutoff_air = previous.air if elapsed > HORIZON else point.air
        air = self.cutoff_air if self.cutoff_air is not None else point.air
        measurement = self._measure(min(elapsed, HORIZON), air)
        if dropped and elapsed < HORIZON:
            if isinstance(measurement, str):
                return measurement
            return {
                **self.start.context(),
                **self.early,
                "started": self.start.time,
                "time": point.time,
                "end_air": air,
                "levels": self.levels,
                "speed": measurement["speed"],
                "heating_minutes": round(self.heat.seconds / MINUTE, 2),
            }
        if self.reached is None or point.air < self.start.target:
            self.progress = measurement if isinstance(measurement, dict) else None
        if self.delay is None:
            if point.air < self.start.air + 0.1 - 1e-6:
                self.rising = None
            elif self.rising is None:
                self.rising = elapsed
            elif elapsed - self.rising >= 3 * MINUTE:
                self.delay = self.rising / MINUTE
        if dropped or point.air < self.start.target:
            self.reached = None
            self.at_target = None
        elif self.reached is None and elapsed <= HORIZON:
            self.reached = elapsed
            # Keep the five-minute confirmation period out of the measurements.
            self.at_target = self.heat.summary()
        if not held and (self.reached is not None or elapsed < HORIZON):
            return None
        minutes = self.reached / MINUTE if self.reached is not None else None
        row = {
            **self.start.context(),
            **(self.at_target or self.heat.summary()),
            **self.early,
            "started": self.start.time,
            "time": point.time,
            "minutes": minutes,
            "levels": self.levels
            if minutes is not None or isinstance(measurement, dict)
            else {},
            "delay": self.delay,
            "speed": (self.start.target - self.start.air) * HOUR / self.reached
            if self.reached is not None and self.reached >= 5 * MINUTE
            else None,
            "estimate": self.prediction["minutes"] if self.prediction else None,
            "revised_estimate": self.revised["minutes"] if self.revised else None,
            "revised_error": None,
            "error": None,
            "baseline_error": None,
        }
        if minutes is None:
            # Keep one failed cycle in the forecast denominator, never a
            # second partial observation for the same rise.
            row["final_air"] = air
            if isinstance(measurement, dict):
                row["speed"] = measurement["speed"]
        if self.prediction and minutes is not None:
            row["error"] = abs(row["estimate"] - minutes)
            row["baseline_error"] = abs(self.prediction["baseline"] - minutes)
        if self.revised and minutes is not None:
            row["revised_error"] = abs(row["revised_estimate"] - minutes)
        return row


@dataclass(slots=True)
class Rest:
    """Track a possible post-heating peak, then measure cooling in hourly windows."""

    start: Reading
    heating_target: float | None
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
        if (
            self.heating_target is not None
            and not point.heating
            and 0 < elapsed <= SETTLING
        ):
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
            "overshoot": max(0, self.peak.air - self.start.target)
            if self.start.target == self.heating_target
            else None,
        }


@dataclass(slots=True)
class HeatCheck:
    """One comparison per continuous heating request, separate from learning."""

    due: float
    minimum: float

    @classmethod
    def start(cls, point, history):
        # A cold supply may itself explain the problem. Compare against typical
        # operation, without requiring the same initial water temperature.
        level = min(ceil((point.air + 0.5) * 2) / 2, point.target)
        for target in dict.fromkeys((level, point.target)):
            forecast = _forecast(history, replace(point, target=target, water=None))
            if forecast and forecast["confidence"] != "low":
                margin = max(10, 2 * forecast["spread"])
                wait = max(30, forecast["minutes"] + margin)
                return cls(
                    point.time + wait * MINUTE, point.air + (target - point.air) / 3
                )
        return None


class RoomModel:
    """Keep bounded observations. In-progress cycles never span restarts."""

    def __init__(self, history=None, last_skipped=None):
        saved = history if isinstance(history, dict) else {}
        self.history = {
            key: _restore(saved.get(key), fields) for key, fields in SERIES.items()
        }
        self.last_skipped = None
        if isinstance(last_skipped, dict):
            stamp = last_skipped.get("time")
            reason = last_skipped.get("reason")
            # Only restore dates the panel can display (years 1970–9999).
            if (
                type(stamp) in (float, int)
                and 0 <= stamp < 253_402_300_800
                and isinstance(reason, str)
            ):
                self.skip(stamp, reason)
        self.interrupt()

    def predict(self, point):
        """Estimate before changing the setpoint, without starting an observation."""
        if point.air >= point.target:
            return 0
        forecast = _forecast(self.history, point)
        return forecast["minutes"] if forecast else None

    def can_coast(self, point, remaining, *, active=False):
        """Reserve a margin for heat loss until the scheduled drop."""
        peaks = [
            row
            for row in self.history["peaks"]
            if row["gain"] is not None and row["lag"] is not None
        ]
        if len(peaks) < MIN_MATCHES or point.air < point.target - 0.2:
            return False
        # The valve normally becomes idle after the lower setpoint is sent.
        if active:
            return True
        if not point.heating:
            return False
        loss = _loss_rate(self.history["cooling"], point)
        lag = _recent([(r["time"], r["lag"]) for r in peaks]) * MINUTE
        if loss is None or not 0 < remaining <= min(SETTLING, lag):
            return False
        gain = _recent([(r["time"], r["gain"]) for r in peaks])
        return (
            gain > 0
            and point.air + gain * remaining / lag - loss * remaining / HOUR
            >= point.target
        )

    def _check_heat(self, previous, point):
        if not point.heating or point.target - point.air < 0.5:
            self.check = self.slow_heating = None
            return
        if (
            not previous
            or not previous.heating
            or previous.target != point.target
            or previous.target - previous.air < 0.5
        ):
            self.check = HeatCheck.start(point, self.history)
        self.slow_heating = None
        if (
            self.check
            and point.observed >= self.check.due
            and point.air < self.check.minimum
        ):
            self.slow_heating = "slow"
            if point.water is not None:
                self.slow_heating = (
                    "cold_water" if point.water - point.air < 5 else "warm_water"
                )

    def skip(self, start, reason):
        """Keep one diagnostic, outside the observations used for forecasts."""
        self.last_skipped = {"time": start, "reason": reason}

    def interrupt(self, reason=None, *, awaiting_confirmation=False):
        if reason and self.rise:
            self.skip(self.rise.start.time, reason)
        if not awaiting_confirmation:
            self.confirmed = None
        self.check = self.slow_heating = None
        self.previous = None
        self.rise = None
        self.rest = None
        self.heating_target = None
        self.drop = None

    def pending_drop(self, point):
        """Freeze at the first event until both controller and valve agree."""
        self.check = self.slow_heating = None
        self.previous = None
        if self.drop is None:
            self.drop = point

    def _record(self, series, row):
        rows = self.history[series]
        rows.append(row)
        del rows[:-MAX_RECORDS]

    def observe(self, point):
        """Return True only when a completed observation needs persisting."""
        prior = self.confirmed
        if prior and point.time < prior.time:
            return False
        changed = False
        if prior and point.time - prior.time > MAX_GAP:
            self.interrupt("gap")
            if point.target > prior.target:
                self.skip(point.time, "gap")
        elif prior and self.drop and self.drop.target != point.target:
            self.interrupt("setpoint")
        elif prior and point.target > prior.target:
            self.interrupt("setpoint")
            if round(point.target - point.air, 3) >= MIN_RISE:
                self.rise = Rise(point, _forecast(self.history, point))
            else:
                self.skip(point.time, "small_gap")

        previous = self.previous
        self._check_heat(previous, point)
        self.confirmed = self.previous = point
        if self.rise:
            # A pending drop freezes the observation at its first report.
            result = self.rise.observe(
                prior if self.drop else previous,
                self.drop or point,
                self.history,
            )
            if isinstance(result, str):
                self.skip(self.rise.start.time, result)
            elif result:
                self._record("partials" if "end_air" in result else "cycles", result)
                changed = True
            if result is not None:
                self.rise = None
        self.drop = None

        # A heat-mode thermostat without hvac_action provides no evidence of rest.
        if self.rest and point.heating is not None:
            if observation := self.rest.observe(point):
                self._record(*observation)
                changed = True
        if point.heating is not False:
            self.rest = None
        elif self.rest is None:
            self.rest = Rest(point, self.heating_target)
        # A valve may report idle after the lower setpoint has been confirmed.
        self.heating_target = (
            (self.heating_target or point.target) if point.heating else None
        )
        return changed

    def summary(self):
        cycles, peaks, cooling, partials = (self.history[k] for k in SERIES)
        times = [r["minutes"] for r in cycles if r["minutes"] is not None]
        usable = sum(
            r.get("minutes") is not None or bool(r.get("levels"))
            for r in cycles + partials
        )
        errors = [r for r in cycles if r.get("error") is not None]
        paired = [r for r in errors if r.get("revised_error") is not None]
        typical = median(times) if times else None
        return {
            "count": len(cycles),
            "partials": len(partials),
            "reached": len(times),
            # Lower bound only. Forecasts still require comparable conditions.
            "usable": usable,
            "needed": max(0, MIN_MATCHES - usable),
            "minutes": round(typical, 2) if times else None,
            "spread": round(median(abs(t - typical) for t in times), 1)
            if times
            else None,
            "delay": _typical(cycles, "delay"),
            "speed": _typical(cycles + partials, "speed"),
            "gain": _typical(peaks, "gain"),
            "lag": _typical(peaks, "lag"),
            "overshoot": _typical(peaks, "overshoot"),
            "peaks": len(peaks),
            "cooling": _typical(cooling, "rate"),
            "cooling_now": round(loss, 2)
            if (loss := _loss_rate(cooling, self.previous)) is not None
            else None,
            "slow_heating": self.slow_heating,
            "rests": len(cooling),
            "tested": len(errors),
            "last_skipped": self.last_skipped,
            "error": _typical(errors, "error"),
            "baseline_error": _typical(errors, "baseline_error"),
            "paired": len(paired),
            "paired_error": _typical(paired, "error"),
            "revised_error": _typical(paired, "revised_error"),
            "confirming": self.rise is not None and self.rise.reached is not None,
            "current": self.rise.prediction if self.rise else None,
            "revised": self.rise.revised if self.rise else None,
            "live_heat": self.rise.live_heat() if self.rise else None,
            "started": self.rise.start.time if self.rise else None,
            "recent": sorted(cycles[-6:] + partials[-6:], key=lambda r: r["time"])[-6:],
        }
