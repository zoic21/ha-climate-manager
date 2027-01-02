"""Room observations and scheduling based on a single fitted thermal balance."""

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from math import ceil, isfinite

from . import solar
from .physics import (
    CHECK_WINDOW,
    MIN_MATCHES,
    Balance,
    Confidence,
    confidence,
    fit,
    recent,
)

MINUTE = 60
HOUR = 3600
DAY = 24 * HOUR
HORIZON = 4 * HOUR  # Limit on automatic preheat, never on observations.
MAX_GAP = 45 * MINUTE
SETTLING = 30 * MINUTE
WINDOW = 15 * MINUTE
MIN_GAIN = 0.5
HOLD_TIME = 30 * MINUTE
HOLD_GAP = 0.2
HOLD_SPAN = 0.1
CONFIRMATION = 5 * MINUTE
MAX_RECORDS = 120
SERIES = ("heating", "peaks", "cooling")
MATCH_TOLERANCE = 5 * MINUTE  # One live update interval.
BIASES = {"error_30": "bias_30", "error_60": "bias_60", "arrival_error": "arrival_bias"}


@dataclass(frozen=True, slots=True)
class Reading:
    time: float
    air: float
    target: float
    heating: bool | None
    outdoor: float | None = None
    air_time: float | None = None
    sources: tuple[str, ...] = ()
    irradiance: float | None = None

    @property
    def observed(self):
        return self.air_time if self.air_time is not None else self.time

    @property
    def gap(self):
        return round(self.target - self.air, 3)

    def follows(self, previous):
        """Frequent valve events cannot fill a gap in wall sensor reports."""
        return (
            self.sources == previous.sources
            and 0 <= self.time - previous.time <= MAX_GAP
            and 0 <= self.observed - previous.observed <= MAX_GAP
        )


@dataclass(slots=True)
class ForecastTrial:
    """One frozen prediction per uninterrupted request, independent of training."""

    start: Reading
    curve: list
    arrival: float | None
    phase: str | None = None
    errors: dict = field(default_factory=dict)

    @classmethod
    def begin(cls, model, point, stopped, phase):
        air, target, outdoor = point.air, point.target, point.outdoor
        if point.heating:
            if not model.learned:
                return None
            arrival = model.warmup(air, target, outdoor)
        else:
            if not model.loss:
                return None
            arrival = model.cooldown(air, target, outdoor, stopped)
        curve = model.projection(60, air, target, outdoor, stopped=stopped)
        return cls(point, curve, arrival, phase) if curve else None

    def record(self):
        row = {"time": self.start.time, **self.errors}
        if self.phase:
            row["phase"] = self.phase
        return row

    def _error(self, key, delta, digits):
        signed = round(delta, digits)
        self.errors[key] = abs(signed)
        self.errors[BIASES[key]] = signed

    def observe(self, previous, point):
        """Interpolate only between consecutive real air reports, never beyond them."""
        left = max(previous.observed, self.start.time)
        right = point.observed
        if right <= left:
            return False
        before = len(self.errors)
        change = point.air - previous.air
        for minutes in (30, 60):
            at = self.start.time + minutes * MINUTE
            if left < at <= right:
                actual = previous.air + change * (at - left) / (right - left)
                self._error(f"error_{minutes}", self.curve[minutes] - actual, 4)
        if self.arrival is not None and change and "arrival_error" not in self.errors:
            fraction = (self.start.target - previous.air) / change
            if 0 < fraction <= 1:
                reached = (left + fraction * (right - left) - self.start.time) / MINUTE
                self._error("arrival_error", self.arrival - reached, 2)
        return len(self.errors) != before


def _bias(rows, key):
    values = [(r["time"], r[key]) for r in rows if key in r]
    return {"bias": recent(values), "bias_count": len(values)} if values else {}


def _validation(rows):
    result = {}
    for key, signed in BIASES.items():
        by_start = {r["time"]: r for r in rows if key in r}
        last = [by_start[t] for t in sorted(by_start)[-CHECK_WINDOW:]]
        if last:
            result[key] = {
                "median": recent([(r["time"], r[key]) for r in last]),
                "count": len(last),
                **_bias(last, signed),
            }
    return result


def _median(rows, key):
    value = recent([(r["time"], r[key]) for r in rows if r.get(key) is not None])
    return round(value, 2) if value is not None else None


def adjusted_minutes(minutes, correction):
    """Feedback can shorten the estimate at most by half, within the control horizon."""
    if not minutes:
        return minutes
    return round(min(HORIZON / MINUTE, max(minutes / 2, minutes + correction)), 2)


def _bands(high, low=0, step=0.5):
    """Split a path at band boundaries, e.g. 1.2 → 0.3 gives .2, .5, .2."""
    for i in range(ceil(high / step), 0, -1):
        upper = i * step
        width = min(high, upper) - max(low, upper - step)
        if width <= 0:
            break
        yield upper, width


def _cooling_gap(air, outdoor):
    if outdoor is None or air <= outdoor:
        return None
    return 5 * ceil(round(air - outdoor, 3) / 5)


def _rates(rows, heating):
    """Observed bands for the Analyse charts only."""
    samples = defaultdict(list)
    for row in rows:
        if heating:
            for upper, speed in row["rates"].items():
                samples[float(upper)].append((row["time"], speed))
        elif row.get("air") is not None and (
            gap := _cooling_gap(row["air"], row.get("outdoor"))
        ):
            samples[gap].append((row["time"], row["rate"]))
    table = {}
    for gap, values in sorted(samples.items()):
        rate = recent(values)
        # Stalls and losses still weigh on the median. Only a rise demonstrates heating.
        matches = sum(v > 0 for _, v in values) if heating else len(values)
        table[gap] = dict(
            gap=gap,
            rate=rate,
            count=len(values),
            confidence=confidence(values, rate, matches).level,
        )
        if heating:
            table[gap]["rises"] = matches
    return table


@dataclass(slots=True)
class Plateau:
    """Keep the rise up to the first stable reading, without storing raw samples."""

    since: float
    low: float
    high: float
    before: dict
    confirmed: bool = False

    def extend(self, point):
        self.low = min(self.low, point.air)
        self.high = max(self.high, point.air)
        if abs(point.gap) > HOLD_GAP or round(self.high - self.low, 9) > HOLD_SPAN:
            return False
        self.confirmed = point.observed - self.since >= HOLD_TIME
        return True


@dataclass(slots=True)
class Heating:
    """One vote per uninterrupted heating cycle in each band it traverses."""

    start: Reading
    forecast: Balance | None
    known_start: bool = False
    cycle: float = field(init=False)
    window_time: float = field(init=False)
    window_air: float = field(init=False)
    sample_age: float = field(init=False)
    totals: dict = field(default_factory=dict)
    plateau: Plateau | None = None
    first: tuple[float, float] | None = None
    uninterrupted: bool = True
    outdoor: float | None = None

    def __post_init__(self):
        self.cycle = self.start.time
        self.outdoor = self.start.outdoor
        self.reset_window(self.start)

    def resume(self, row):
        """Recover one vote per band. The unobserved gap contributes no heat or time."""
        durations = row.get("durations")
        if (
            not isinstance(durations, dict)
            or not 0 <= self.start.time - row["time"] <= MAX_GAP
        ):
            return
        if durations.keys() != row["rates"].keys() or not all(
            type(s) in (int, float) and isfinite(s) and s > 0
            for s in durations.values()
        ):
            return
        self.uninterrupted = False
        self.cycle = row["started"]
        self.totals = {
            float(k): (row["rates"][k] * seconds / HOUR, seconds)
            for k, seconds in durations.items()
        }

    def reset_window(self, point):
        if self.totals:
            self.uninterrupted = False
        self.window_time, self.window_air = point.time, point.air
        self.sample_age = point.time - point.observed
        self.plateau = None

    @property
    def holding(self):
        return self.plateau is not None and self.plateau.confirmed

    def _track_plateau(self, previous, point):
        if self.plateau is None and abs(previous.gap) <= HOLD_GAP:
            # Entry can fall between two window boundaries. Keep that last
            # fraction only when the rise already qualified for measurement.
            since = max(self.window_time, previous.observed)
            if not self.totals and since > self.window_time:
                # Do not cut a rise in two before its first qualifying window.
                return
            before = self.totals.copy()
            if since > self.window_time:
                self._add(
                    previous.target, previous.air, since - self.window_time, before
                )
            self.plateau = Plateau(since, previous.air, previous.air, before)
        if self.plateau and (
            previous.target != point.target or not self.plateau.extend(point)
        ):
            self.plateau = None

    def _add(self, target, air, duration, totals):
        gap = round(target - self.window_air, 9)
        if gap <= 0:
            return
        end_gap = round(target - air, 9)
        gain = gap - end_gap
        if gain == 0:
            # A stall away from the setpoint still contributes time.
            portions = [(ceil(gap * 2) / 2, 1)]
        else:
            end_gap = max(0, end_gap)
            portions = [
                (upper, width / abs(gain))
                for upper, width in _bands(max(gap, end_gap), min(gap, end_gap))
            ]
        for upper, fraction in portions:
            degrees, seconds = totals.get(upper, (0, 0))
            totals[upper] = (
                degrees + gain * fraction,
                seconds + duration * fraction,
            )

    def measure(self, previous, point):
        """Close disjoint windows at +0.5 °C or 15 minutes of reported heating."""
        end = point.observed
        before = max(previous.observed, self.window_time)
        if end <= self.window_time:
            return None
        # If most of the measurement interval predates heating, its gain
        # cannot be attributed to this run. Start at the first new report.
        if self.sample_age > end - self.window_time:
            if not self.totals:
                self.start = point
            self.reset_window(point)
            return None
        self.sample_age = 0

        was_holding = self.holding
        self._track_plateau(previous, point)
        if self.holding:
            # Undo provisional windows once, then skip the entire plateau.
            if was_holding and end - self.window_time < WINDOW:
                return None
            self.totals = self.plateau.before
            self.window_time, self.window_air = end, point.air
            return self._row() if self.totals else None
        if was_holding:
            # Start a new measurement, keeping the same cycle and its bands.
            self.start = point
            self.reset_window(point)
            return None
        if self.plateau and not self.totals and point.heating:
            # A cycle starting at the setpoint may be pure maintenance. Keep
            # the window open until the temperature moves or the valve stops.
            return None

        start = self.window_time
        while self.window_time < end:
            # A deferred first window can already exceed 15 minutes. Close
            # it at the last report before interpolating any later readings.
            boundary = min(end, max(self.window_time + WINDOW, before))
            duration = boundary - self.window_time
            if duration < 1:
                break
            if duration < WINDOW and round(point.air - self.window_air, 9) < MIN_GAIN:
                # A stop completes an already qualified cycle, never starts one.
                if point.heating or not self.totals:
                    break
            air = point.air
            if boundary < end:
                # A delayed air report can span several 15-minute boundaries.
                left = max(before, self.window_time)
                first = previous.air if before >= self.window_time else self.window_air
                air = first + (point.air - first) * (boundary - left) / (end - left)
            if not self.totals:
                self.first = duration / MINUTE, air - self.window_air
            self.outdoor = point.outdoor
            self._add(previous.target, air, duration, self.totals)
            self.window_time, self.window_air = boundary, air
        if self.window_time == start or not self.totals:
            return None
        return self._row()

    def _row(self):
        gain = sum(d for d, _ in self.totals.values())
        seconds = sum(s for _, s in self.totals.values())
        row = dict(
            started=self.cycle,
            time=self.window_time,
            gain=round(gain, 3),
            minutes=round(seconds / MINUTE, 2),
            speed=round(gain * HOUR / seconds, 8),
            rates={str(k): round(d * HOUR / s, 8) for k, (d, s) in self.totals.items()},
        )

        if self.uninterrupted:
            row["air"] = self.start.air
            if self.start.outdoor is not None and self.outdoor is not None:
                row["outdoor"] = (self.start.outdoor + self.outdoor) / 2
            if self.first:
                row["first_minutes"], row["first_gain"] = self.first
        return row

    def check_forecast(self, row):
        """Score only the final rise, never a partial window or a resumed run."""
        if not (
            self.uninterrupted
            and self.forecast
            and self.forecast.learned
            and 0 < row["minutes"] <= HORIZON / MINUTE
        ):
            return
        air, minutes, gain = self.start.air, row["minutes"], row["gain"]
        row["net_bias"] = self.forecast.heating_bias(air, None, minutes, gain)
        row["net_error"] = abs(row["net_bias"])
        if row.get("outdoor") is not None and self.forecast.reference is not None:
            row["forecast_bias"] = self.forecast.heating_bias(
                air, self.start.outdoor, minutes, gain
            )
            row["forecast_error"] = abs(row["forecast_bias"])

    def live(self, point):
        elapsed = max(0, point.observed - self.start.time)
        gain = round(point.air - self.start.air, 3)
        return dict(
            minutes=elapsed / MINUTE,
            gain=gain,
            speed=round(gain * HOUR / elapsed, 2)
            if self.totals and elapsed > 0 and self.window_time > self.start.time
            else None,
        )


@dataclass(slots=True)
class Rest:
    """Track a possible post-heating peak, then measure cooling in hourly windows."""

    start: Reading
    heating_target: float | None
    heating_minutes: float | None = None
    peak: Reading | None = None
    baseline: Reading | None = None
    forecast: Balance | None = None
    external_gain: bool = False
    energy: float | None = 0
    light: tuple[float, float] | None = None

    def sample_light(self, stamp, watts):
        """Integrate changes in sunlight independently of wall probe updates."""
        if self.baseline is None or self.energy is None:
            return
        if watts is None:
            self.energy = None
            return
        if self.light:
            last, power = self.light
            if stamp < last:
                return
            if stamp - last > solar.MAX_AGE:
                self.energy = None
                return
            self.energy += (stamp - last) * (power + watts) / 2
        self.light = stamp, watts

    def _begin_window(self, point):
        self.baseline = point
        self.energy = 0
        self.light = None
        self.sample_light(point.time, point.irradiance)

    def observe(self, point):
        if self.baseline is not None:
            self.sample_light(point.time, point.irradiance)
            elapsed = point.observed - self.baseline.observed
            if point.heating or elapsed < HOUR:
                return None
            first = self.baseline
            self.external_gain = point.air > first.air
            irradiance = (self.energy or 0) / (point.time - first.time)
            self._begin_window(point)
            row = {
                "time": point.observed,
                "rate": (first.air - point.air) * HOUR / elapsed,
                "hours": elapsed / HOUR,
                "outdoor": (first.outdoor + point.outdoor) / 2
                if first.outdoor is not None and point.outdoor is not None
                else None,
                "air": first.air,
            }
            if irradiance >= solar.MIN_WATTS:
                row["irradiance"] = round(irradiance, 2)
            if self.external_gain and "irradiance" not in row:
                return None
            if self.forecast and self.forecast.loss and row["outdoor"] is not None:
                predicted = self.forecast.coast(
                    first.air, first.outdoor, elapsed / MINUTE
                )
                row["forecast_bias"] = round(predicted - point.air, 4)
                row["forecast_error"] = abs(row["forecast_bias"])
            return "cooling", row

        elapsed = point.observed - self.start.time
        if (
            self.heating_target is not None
            and not point.heating
            and 0 < elapsed <= SETTLING
        ):
            best = self.peak or self.start
            self.peak = point if point.air > best.air else best
        if not point.heating and elapsed < SETTLING:
            return None
        self._begin_window(point)
        # A stop without a subsequent idle reading gives no evidence of zero gain.
        if self.peak is None or elapsed < 10 * MINUTE:
            return None
        return "peaks", {
            "time": point.time,
            **(
                {"heating_minutes": self.heating_minutes}
                if self.heating_minutes
                else {}
            ),
            "gain": self.peak.air - self.start.air,
            "lag": max(0, self.peak.observed - self.start.time) / MINUTE,
            "overshoot": max(0, self.peak.air - self.start.target)
            if self.start.target == self.heating_target
            else None,
        }


def _restore(rows, series):
    """Reuse old cooling/peak records. Whole-rise durations are not band rates."""
    if not isinstance(rows, list):
        return []

    def number(x):
        return type(x) in (float, int) and isfinite(x)

    required = {
        "checks": (),
        "heating": ("started", "minutes", "gain", "speed"),
        "peaks": ("gain", "lag"),
        "cooling": ("rate",),
        "solar": ("air", "rate", "hours", "irradiance"),
    }[series]
    valid = []
    for row in rows[-MAX_RECORDS:]:
        if not isinstance(row, dict) or not all(
            number(row.get(k)) for k in ("time", *required)
        ):
            continue
        if any(
            row.get(k) is not None and not number(row[k])
            for k in (
                "outdoor",
                "air",
                "overshoot",
                "hours",
                "first_minutes",
                "first_gain",
            )
        ):
            continue
        if not 0 <= row["time"] < 253_402_300_800:
            continue
        if series == "checks":
            errors = {k: row[k] for k in BIASES if number(row.get(k)) and row[k] >= 0}
            if errors:
                for key, signed in BIASES.items():
                    if number(row.get(signed)) and abs(row[signed]) == errors.get(key):
                        errors[signed] = row[signed]
                if row.get("phase") in ("after_heat", "steady"):
                    errors["phase"] = row["phase"]
                valid.append({"time": row["time"], **errors})
            continue
        if series == "solar" and not (
            1 <= row["hours"] <= 2
            and solar.MIN_WATTS <= row["irradiance"] <= solar.MAX_WATTS
            and -20 <= row["air"] <= 60
            and abs(row["rate"]) <= 80
        ):
            continue
        if series == "cooling" and (
            not 0 < (row.get("hours", 1) or 0) <= 24 or row["rate"] < 0
        ):
            continue
        if series == "peaks" and (row["gain"] < 0 or row["lag"] < 0):
            continue
        if series == "heating":
            if row["minutes"] <= 0 or (
                "first_minutes" in row
                and (
                    (row["first_minutes"] or 0) <= 0
                    or row.get("first_gain") is None
                    or row.get("air") is None
                )
            ):
                continue
            rates = row.get("rates")
            if (
                not isinstance(rates, dict)
                or not rates
                or not all(
                    isinstance(k, str) and k in HEAT_BANDS and number(v)
                    for k, v in rates.items()
                )
            ):
                continue
        # A live model closes its own last row. Never mutate the saved snapshot.
        copy = row.copy()
        for key in ("forecast_error", "net_error"):
            if key in copy and (not number(copy[key]) or copy[key] < 0):
                copy.pop(key)
        for key in ("net", "forecast"):
            signed = key + "_bias"
            if not number(copy.get(signed)) or abs(copy[signed]) != copy.get(
                key + "_error"
            ):
                copy.pop(signed, None)
        if series == "peaks" and (
            not number(copy.get("heating_minutes")) or copy["heating_minutes"] <= 0
        ):
            copy.pop("heating_minutes", None)
        valid.append(copy)
    return valid


HEAT_BANDS = {
    str(i / 2) for i in range(1, 91)
}  # Sensor floor −20 °C, target ceiling 25 °C.


class RoomModel:
    """Bounded observations, shared by Recorder replay and live control."""

    def __init__(self, history=None, location=None):
        self.location = location
        saved = history if isinstance(history, dict) else {}
        self.history = {key: _restore(saved.get(key), key) for key in SERIES}
        if samples := _restore(saved.get("solar"), "solar"):
            self.history["solar"] = samples
        for series in ("heating", "cooling"):
            previous = "previous_" + series
            if saved.get(previous):
                self.history[previous] = _restore(saved[previous], series)
        for key in ("heating_checks", "cooling_checks", "steady_checks"):
            if checks := _restore(saved.get(key), "checks"):
                self.history[key] = checks
        self.last_recalculation = None
        self._measured = None
        self._restored = bool(self.history["heating"])
        self.interrupt()

    def interrupt(self, reason=None, *, pending=False):
        """Stop the live observation without changing the saved measurements."""
        self.pause_reason = reason
        self.mode_wait = False
        if pending and self.previous and self.previous.heating:
            self.pending_heat = self.previous
            if self.heating:
                self.heating.known_start = False
        elif not pending:
            self.pending_heat = None
        self.trial = self.steady = None
        self.previous = self.rest = self.check = self.slow_heating = None
        if not pending:
            self.heating = None
        return False

    def prepend(self, past, *, heating_only):
        """Join Recorder and live data without counting an ongoing cycle twice."""
        if (
            past.heating
            and past.previous
            and self.heating
            and self.previous
            and not self.history["heating"]
            and 0 <= self.heating.start.time - past.previous.time <= MAX_GAP
        ):
            past.observe(self.previous)
            self.heating = past.heating
        for series in ("heating",) if heating_only else SERIES:
            earlier, live = past.history[series], self.history[series]
            if live:
                # A retry can cover time already learned during the first boot.
                cutoff = live[0].get("started", live[0]["time"])
                earlier = [row for row in earlier if row["time"] < cutoff]
            self.history[series] = (earlier + live)[-MAX_RECORDS:]

        self.merge_solar(past)
        self.merge_checks(past, heating_only=heating_only)

    def merge_solar(self, past, *, include_nights=False):
        if not past.history.get("solar"):
            return
        self._merge_windows("solar", past.history["solar"])
        if include_nights and self.location:
            # Even one recent live reading used to block the entire reference.
            nights = (
                r for r in past.history["cooling"] if solar.dark(r, self.location)
            )
            self._merge_windows("cooling", nights)

    def _merge_windows(self, series, samples):
        rows = self.history.get(series, [])
        # Recorder cannot replace a live sample or count a shifted window twice.
        cutoff = (
            self.rest.baseline.observed
            if self.rest and self.rest.baseline
            else float("inf")
        )
        extra = [
            r
            for r in samples
            if r["time"] <= cutoff
            and all(
                r["time"] <= live["time"] - live.get("hours", 1) * HOUR
                or live["time"] <= r["time"] - r["hours"] * HOUR
                for live in rows
            )
        ]
        if extra:
            self.history[series] = sorted(rows + extra, key=lambda r: r["time"])[
                -MAX_RECORDS:
            ]

    def merge_checks(self, past, *, heating_only=False):
        """Fill missing checks, preserving live outcomes and one vote per episode."""
        keys = (
            ("heating_checks",)
            if heating_only
            else ("heating_checks", "cooling_checks", "steady_checks")
        )
        for key in keys:
            saved = self.history.get(key, [])
            updated = list(saved)
            for row in past.history.get(key, []):
                if (
                    self.trial
                    and row["time"] >= self.trial.start.time - MATCH_TOLERANCE
                ):
                    continue
                matches = [
                    i
                    for i, old in enumerate(saved)
                    if abs(row["time"] - old["time"]) <= MATCH_TOLERANCE
                ]
                if not matches:
                    updated.append(row)
                elif len(matches) == 1:
                    i = matches[0]
                    old = saved[i]
                    if old["time"] != row["time"]:
                        continue
                    # An absolute error on disk does not tell us its sign. Only
                    # backfill the direction when replay reproduces the same error.
                    extra = {
                        signed: row[signed]
                        for metric, signed in BIASES.items()
                        if signed in row and old.get(metric) == row[metric]
                    }
                    if "phase" in row:
                        extra["phase"] = row["phase"]
                    updated[i] = {**extra, **old}
            if updated != saved:
                self.history[key] = sorted(updated, key=lambda row: row["time"])[
                    -MAX_RECORDS:
                ]

    def _start_trial(self, point):
        """Freeze the first usable prediction for this activity and target."""
        if point.time - point.observed > MATCH_TOLERANCE:
            return None
        if point.heating:
            if (
                point.gap <= 0
                or self.heating.start is not point
                or not self.heating.uninterrupted
            ):
                return None
        elif (
            point.gap >= 0
            or point.outdoor is None
            or len(self.history["cooling"]) < MIN_MATCHES
        ):
            return None
        stopped = self._stopped(point)
        # On startup the radiator may have just stopped. Wait for 30 minutes
        # of observed rest before classifying a forecast as steady.
        phase = None
        if self.rest and self.rest.baseline:
            phase = "steady"
        elif stopped is not None:
            phase = "after_heat"
        return ForecastTrial.begin(self._balance(point), point, stopped, phase)

    def _record(self, series, row):
        rows = self.history.setdefault(series, [])
        identity = "started" if series == "heating" else "time"
        if rows and rows[-1][identity] == row[identity]:
            rows[-1] = row
        else:
            rows.append(row)
            del rows[:-MAX_RECORDS]

    def _balance(self, point=None):
        # A horizon can be checked between two changes to the measured rates.
        # Irradiance drives the forecast, not the fit. Losing the sensor must
        # not bring sunny samples back into the shaded cooling reference.
        series = tuple(
            self.history.get(k, [])
            for k in (*SERIES, "heating_checks", "cooling_checks", "solar")
        )
        if series != self._measured:
            heating, peaks, cooling, heat_checks, cool_checks, observations = series
            self._validation = {
                "heating": _validation(heat_checks),
                "cooling": _validation(cool_checks),
            }
            self._fit = fit(
                heating,
                cooling,
                peaks,
                self._validation,
                observations=observations,
                location=self.location,
            )
            self._measured = tuple([row.copy() for row in rows] for rows in series)
        balance = self._fit.at(point.time, point.irradiance) if point else self._fit
        if self.rest and self.rest.heating_minutes and not self.rest.baseline:
            return balance.after_heat(self.history["peaks"], self.rest.heating_minutes)
        return balance

    def comfort_estimate(self, stamp, base, outdoor, irradiance):
        point = Reading(stamp, base, base, False, outdoor, irradiance=irradiance)
        return self._balance(point).comfort_estimate(base, outdoor, irradiance)

    def _heating_minutes(self, point):
        if self.heating and self.heating.known_start:
            return max(0, (point.time - self.heating.start.time) / MINUTE)
        return None

    def _elapsed(self, point):
        if point.heating and self.heating:
            return max(0, (point.observed - self.heating.start.time) / MINUTE)
        return 0

    def _stopped(self, point):
        if self.rest and self.rest.heating_target is not None:
            return max(0, (point.observed - self.rest.start.time) / MINUTE)
        return None

    def predict(self, point, *, remaining=0, floor=None, correction=0):
        """Raw minutes of heat at the latest feasible start before a deadline."""
        if point.gap <= 0:
            return 0
        model = self._balance(point)
        if not model.learned or model.confidence(point.outdoor).level == "low":
            return None
        elapsed = self._elapsed(point)
        stopped = self._stopped(point)
        horizon = HORIZON // MINUTE

        def duration(wait):
            air = point.air
            age = elapsed
            if wait:
                if point.heating and floor is not None and air < floor:
                    # Heating already in progress towards the current lower setpoint.
                    air = min(floor, model.warming(air, point.outdoor, wait, elapsed))
                    age += wait
                else:
                    air = model.coast(air, point.outdoor, wait, stopped)
                    if floor is not None:
                        air = max(air, min(point.air, floor))
                    age = 0
            return model.later(wait).warmup(
                air, point.target, point.outdoor, age, horizon
            )

        minutes = duration(0)
        if (
            not minutes
            or remaining <= adjusted_minutes(minutes, correction)
            or (not model.cooling and not point.heating and stopped is None)
        ):
            return minutes
        # Simulate the current setpoint before the change. Find the last safe
        # minute to request heat instead of assuming today's air stays constant.
        low, high = 0, ceil(remaining)
        while high - low > 1:
            wait = (low + high) // 2
            need = duration(wait)
            if (
                need is not None
                and wait + adjusted_minutes(need, correction) <= remaining
            ):
                low, minutes = wait, need
            else:
                high = wait
        return minutes

    @property
    def cooling(self):
        return (
            self.rest is not None
            and not self.rest.external_gain
            and self.previous.gap < 0
        )

    def can_coast(self, point, remaining, *, active=False):
        peaks = self.history["peaks"]
        if len(peaks) < MIN_MATCHES or point.gap > 0.2:
            return False
        if active:
            return True
        # Do not stop a radiator early on the assumption the sun will stay out.
        model = self._balance().after_heat(peaks, self._heating_minutes(point))
        if (
            not point.heating
            or point.outdoor is None
            or model.cooling_quality.level == "low"
            or not 0 < remaining <= min(SETTLING, model.lag * MINUTE)
        ):
            return False
        # Keep a reserve of one passive loss during the early stop.
        minutes = remaining / MINUTE
        reserve = point.air - model.coast(point.air, point.outdoor, minutes)
        return (
            model.coast(point.air, point.outdoor, minutes, 0) - reserve >= point.target
        )

    def _check_heat(self, previous, point):
        """Freeze a reference at the start, before learning from this request."""
        self.slow_heating = None
        if not point.heating:
            self.check = None
            return
        starting = (
            not previous or not previous.heating or previous.target != point.target
        )
        if starting:
            self.check = None
        # The half degree is required to arm, not to keep a running check.
        if self.check and point.air >= self.check[1]:
            self.check = None
        if not self.check and point.gap >= 0.5 and (starting or previous.gap < 0.5):
            model = self._balance()
            if model.learned and model.confidence(point.outdoor).level != "low":
                minutes = model.warmup(
                    point.air, point.air + 0.5, point.outdoor, self._elapsed(point)
                )
                if minutes is not None:
                    wait = max(30, minutes + 10)
                    self.check = (point.time + wait * MINUTE, point.air + 0.5 / 3)
        if self.check and point.observed >= self.check[0] and point.air < self.check[1]:
            self.slow_heating = "slow"

    def _observe_rest(self, point):
        observation = self.rest.observe(point)
        if not observation:
            return False
        series, row = observation
        if "irradiance" in row:
            self._record("solar", row.copy())
            del row["irradiance"]
        if series != "cooling" or not self.rest.external_gain:
            self._record(series, row)
        return True

    def observe(self, point):
        """The previous activity owns the interval ending at this reading."""
        previous = self.previous
        last = previous or self.pending_heat
        if last and point.time < last.time:
            return False
        if last and not point.follows(last):
            self.interrupt()
            previous = last = None
        self.pause_reason = None
        self.mode_wait = False
        if point.heating is None:
            self.interrupt("Activité du thermostat inconnue")
            self.previous = point
            return False
        changed = False
        if previous and previous.target == point.target:
            key = "heating_checks" if previous.heating else "cooling_checks"
            for trial, series in ((self.trial, key), (self.steady, "steady_checks")):
                if trial and trial.observe(previous, point):
                    self._record(series, trial.record())
                    changed = True
        rows = self.history["heating"]
        if previous and self.heating:
            if row := self.heating.measure(previous, point):
                if point.heating:
                    row["durations"] = {
                        str(k): s for k, (_, s) in self.heating.totals.items()
                    }
                self._record("heating", row)
                changed = True
            if not point.heating and rows and rows[-1]["started"] == self.heating.cycle:
                # The last air report can precede the valve's stop event.
                closed = rows[-1].copy()
                self.heating.check_forecast(closed)
                rows[-1] = closed
        if self.rest:
            earlier = self.rest.baseline
            changed |= self._observe_rest(point)
            if not point.heating and self.rest.baseline is not earlier:
                self.rest.forecast = self._balance(point)
        if point.heating:
            self.rest = None
            if not self.heating:
                self.heating = Heating(
                    point,
                    self._balance(point),
                    known_start=previous is not None and previous.heating is False,
                )
                if self._restored and rows:
                    self.heating.resume(rows[-1])
            elif not previous or point.target != previous.target:
                # Even a target change before the first window invalidates
                # the original forecast, but the next rise is still useful.
                self.heating.forecast = None
                self.heating.reset_window(point)
        else:
            heating_minutes = self._heating_minutes(point)
            self.heating = None
            if rows and rows[-1].pop("durations", None):
                changed = True
            if not self.rest or previous.target != point.target:
                self.cooling_since = point.time
            if not self.rest:
                # A valve can acknowledge the new target and idle together.
                # Never add the acknowledgement interval to the measured rise.
                self.rest = Rest(
                    point,
                    last.target if last and last.heating else None,
                    heating_minutes,
                )
        if (
            not previous
            or previous.heating != point.heating
            or previous.target != point.target
        ):
            self.trial = self.steady = None
        # A long idle spell can become predictable once five full windows
        # have elapsed. Start at the first forecast we can actually issue.
        if self.trial is None:
            self.trial = self._start_trial(point)
        elif (
            self.trial.phase != "steady"
            and not self.steady
            and self.rest
            and self.rest.baseline
        ):
            # One diagnostic-only comparison once the radiator has settled.
            self.steady = self._start_trial(point)
        self.pending_heat = None
        self._restored = False
        self._check_heat(previous, point)
        self.previous = point
        return changed

    def summary(self, *, compact=False):
        rows = self.history["heating"]
        cooling = self.history["cooling"]
        model = self._balance(None if compact else self.previous)
        quality = model.confidence(
            self.previous.outdoor if self.previous else model.reference
        )
        # A missing outdoor reading forces the fallback cooling estimate.
        no_outdoor = self.previous is not None and self.previous.outdoor is None
        cooling_quality = (
            Confidence("low", "no_outdoor") if no_outdoor else model.cooling_quality
        )
        status = {
            "count": len(rows),
            "heating_confidence": quality.level if rows else None,
            "cooling_confidence": cooling_quality.level if cooling else None,
            "learned": model.learned,
            "ready": model.learned and quality.level != "low",
            "cooling_down": not self.pause_reason and self.cooling,
            "external_gain": bool(self.rest and self.rest.external_gain),
            "pause_reason": self.pause_reason,
            "slow_heating": self.slow_heating,
        }
        if compact:
            return status
        # Report both fits even if the room is idle, paused or has no ETA.
        # Without a current outdoor reading, keep the historical cooling
        # statistics visible but flag the fallback actually used right now.
        cooling_checks = self.history.get("cooling_checks", [])
        phases = {
            "after_heat": [r for r in cooling_checks if r.get("phase") == "after_heat"],
            "steady": [r for r in cooling_checks if r.get("phase") == "steady"]
            + self.history.get("steady_checks", []),
        }
        diagnostics = {
            "heating": {
                **asdict(quality),
                **self._validation["heating"],
                "level": status["heating_confidence"],
                "total": len(rows),
                "with_outdoor": model.reference is not None and not no_outdoor,
                "last": rows[-1]["time"] if rows else None,
            },
            "cooling": {
                **asdict(model.cooling_quality),
                **self._validation["cooling"],
                "phases": {
                    name: _validation(rows) for name, rows in phases.items() if rows
                },
                "level": status["cooling_confidence"],
                "reason": cooling_quality.reason,
                "total": len(cooling),
                "last": cooling[-1]["time"] if cooling else None,
            },
            "last_recalculation": self.last_recalculation,
        }
        peaks = self.history["peaks"]
        heating_table = _rates(rows, True)
        cooling_table = _rates(cooling, False)
        cooling_rate = _median(cooling, "rate")
        point = self.previous if not self.pause_reason else None
        heating = self.heating if point else None
        holding = bool(heating and heating.holding)
        rising = heating and not holding
        current = None
        if rising and point.gap > 0 and model.rises >= MIN_MATCHES:
            minutes = model.warmup(
                point.air, point.target, point.outdoor, self._elapsed(point)
            )
            if minutes:
                current = dict(
                    minutes=minutes,
                    matches=model.rises,
                    confidence=quality.level,
                )
            since = heating.start.time
        elif status["cooling_down"]:
            quality = cooling_quality
            minutes = model.cooldown(
                point.air, point.target, point.outdoor, self._stopped(point)
            )
            if minutes:
                with_loss = model.loss and point.outdoor is not None
                current = dict(
                    minutes=minutes,
                    matches=model.rests if with_loss else len(cooling),
                    confidence=quality.level,
                )
            since = self.cooling_since
        if current:
            current["arrival"] = (
                max(since, point.observed) + current["minutes"] * MINUTE
            )
            if current["arrival"] < point.time:
                current = None
        band = (
            cooling_table.get(_cooling_gap(point.air, point.outdoor)) if point else None
        )
        return {
            **status,
            "diagnostics": diagnostics,
            "confidence_reason": quality.reason,
            "confidence_error": quality.error,
            "confidence_checks": quality.checked,
            "balance": model.rates(
                point.air if point else None, point.outdoor if point else None
            ),
            "speed": _median(rows, "speed"),
            "model": {
                "power": model.power,
                "reference": model.reference,
                "weather_slope": model.slope,
                "loss": model.loss,
                "inertia": model.tau,
                "inertia_samples": model.inertia_samples,
            },
            "heating": list(heating_table.values()),
            "cooling_by_gap": list(cooling_table.values()),
            "cooling": cooling_rate,
            "cooling_now": round(band["rate"], 2) if band else None,
            "rests": len(cooling),
            "peaks": len(peaks),
            "gain": _median(peaks, "gain"),
            "max_gain": max((row["gain"] for row in peaks), default=None),
            "lag": _median(peaks, "lag"),
            "overshoot": _median(peaks, "overshoot"),
            "current": current,
            "reading": (
                {
                    "air": point.air,
                    "outdoor": point.outdoor,
                    "target": point.target,
                    "heating": point.heating,
                    "time": point.observed,
                }
                if point
                else None
            ),
            "holding": holding,
            "started": heating.start.time if heating else None,
            "live_heat": heating.live(point) if rising else None,
            "observing": point is not None,
            "activity_known": bool(point and point.heating is not None),
            "recent": [
                {k: v for k, v in row.items() if k != "durations"} for row in rows[-6:]
            ],
        }
