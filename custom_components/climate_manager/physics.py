"""One thermal balance per room. Temperatures in °C, rates in °C/h, times in minutes."""

from dataclasses import dataclass, replace
from math import exp, expm1, log, log1p

from . import solar

MIN_MATCHES = 5
HALF_LIFE = 30 * 86400
CHECK_WINDOW = 10
ACCURATE_ERROR = 0.10
MAX_ERROR = 0.25
# Weight, full-credit tolerance and linear falloff (°C or minutes).
METRICS = {
    "error_30": (0.15, ACCURATE_ERROR, MAX_ERROR),
    "error_60": (0.25, ACCURATE_ERROR, MAX_ERROR),
    "arrival_error": (0.30, 10, 30),
}


def recent(samples):
    """Weighted median. Each independent observation has one vote."""
    if not samples:
        return None
    latest = max(t for t, _ in samples)
    ranked = sorted((v, 2 ** ((t - latest) / HALF_LIFE)) for t, v in samples)
    half = sum(w for _, w in ranked) / 2
    for i, (value, weight) in enumerate(ranked):
        half -= weight
        if half == 0 and i + 1 < len(ranked):
            return (value + ranked[i + 1][0]) / 2
        if half <= 0:
            return value


@dataclass(frozen=True, slots=True)
class Confidence:
    level: str
    reason: str | None = None
    error: float | None = None
    checked: int = 0
    usable: int = 0
    spread: float | None = None
    score: float | None = None
    bias: float | None = None
    bias_count: int = 0


def _progress(count):
    """Checks 5 through 10 each earn one sixth of a metric's weight."""
    return max(0, min(count, CHECK_WINDOW) - MIN_MATCHES + 1) / (
        CHECK_WINDOW - MIN_MATCHES + 1
    )


def _accuracy(error, tolerance, span):
    return max(0, 1 - max(0, error - tolerance) / span)


def _score(count, spread, checked, error, validation):
    """Each horizon earns its own share. Never add counts from the same trial."""
    end = _progress(checked) if error is not None else 0
    end_accuracy = _accuracy(error, ACCURATE_ERROR, MAX_ERROR) if end else 0
    weight = points = 0.0
    for key, (share, tolerance, span) in METRICS.items():
        metric = validation.get(key)
        progress = _progress(metric["count"]) if metric else 0
        if progress:
            points += share * progress * _accuracy(metric["median"], tolerance, span)
        # End checks only fill a shortfall. Five cycles checked four ways
        # still earn just one sixth of the accuracy budget.
        points += share * max(0, end - progress) * end_accuracy
        weight += share * max(progress, end)

    volume = min(1, count / 10)
    regularity = max(0, 1 - spread / 0.50)
    initial = 0.40 * volume + 0.60 * regularity
    verified = 0.20 * volume + 0.10 * regularity
    base = initial + (weight / 0.70) * (verified - initial)
    # The ceiling with perfect predictions distinguishes sparse checks from misses.
    return round(base + points, 6), round(base + weight, 6)


def confidence(samples, rate, count, checks=None, validation=None):
    """Keep the original dispersion test for chart bands without cycle data."""
    deviations = []
    errors = []
    for i, (stamp, value) in enumerate(samples):
        margin, error, *bias = checks[i] if checks else (0, None)
        if rate is not None and rate > 0:
            deviations.append((stamp, max(0, abs(value - rate) - margin)))
        if error is not None:
            errors.append((stamp, error, bias[0] if bias else None))
    # Each completed run gets one vote, including when preheat was disabled.
    # A stable historical speed must not hide a recent change in performance.
    errors = errors[-CHECK_WINDOW:]
    if count < MIN_MATCHES:
        return Confidence("low", "few_samples", checked=len(errors), usable=count)
    if not deviations:
        return Confidence("low", "no_change", checked=len(errors), usable=count)
    spread = recent(deviations) / rate
    error = (
        recent([(t, e) for t, e, _ in errors]) if len(errors) >= MIN_MATCHES else None
    )
    signed = [(t, b) for t, _, b in errors if b is not None]
    if checks is None:
        # Descriptive chart bands have no independent forecast history.
        high = count >= 10 and spread <= 0.10
        level = "low" if spread > 0.25 else "high" if high else "medium"
        return Confidence(level, usable=count, spread=spread)
    score, ceiling = _score(count, spread, len(errors), error, validation or {})
    reason = None
    if error is not None and error > MAX_ERROR:
        reason = "forecast_error"
    elif score < 0.50:
        reason = "variable" if ceiling < 0.50 else "accuracy"
    high = count >= 10 and score >= 0.90
    level = "low" if reason else "high" if high else "medium"
    return Confidence(
        level,
        reason,
        error,
        len(errors),
        count,
        spread,
        score,
        recent(signed),
        len(signed),
    )


def _rounding(row, change):
    """Half a display step in °C, inferred conservatively from both endpoints."""
    air = row.get("air")
    if air is not None and change > 0:
        for digits, margin in ((1, 0.05), (2, 0.005)):
            if round(air, digits) == air and abs(round(change, digits) - change) < 1e-8:
                return margin
    return 0


def _loss(rows):
    """At rest, T - Tout decays exponentially. Ignore tiny or reversed gradients."""
    samples = []
    checks = []
    for row in rows:
        if row.get("air") is None or row.get("outdoor") is None:
            continue
        gap = row["air"] - row["outdoor"]
        hours = row.get("hours", 1)
        drop = row["rate"] * hours
        if gap >= 2 and 0 <= drop < gap:
            samples.append((row["time"], -log1p(-drop / gap) / hours))
            margin = -log1p(-_rounding(row, drop) / gap) / hours
            checks.append((margin, row.get("forecast_error"), row.get("forecast_bias")))
    return samples, checks


def _response(minutes, tau, loss):
    """°C per °C/h of heater input for a cold start, including envelope loss.

    Integral of (1 - exp(-t/tau)) * exp(-loss * (duration-t)) in hours.
    The two time constants may coincide.
    """
    hours = minutes / 60
    effective = -expm1(-loss * hours) / loss if loss else hours
    if not tau:
        return effective
    diff = 60 / tau - loss
    if abs(diff) < 1e-8:
        return effective - hours * exp(-loss * hours)
    return effective - (exp(-loss * hours) - exp(-minutes / tau)) / diff


def _passive_drop(row, minutes, loss):
    return max(0, row["air"] - row["outdoor"]) * -expm1(-loss * minutes / 60)


def _inertia(rows, loss):
    """Infer the rising time constant from the first window versus the whole run."""
    samples = []
    for row in rows:
        first = row.get("first_minutes")
        total = row["minutes"]
        if not first or total < first + 5 or row["gain"] < 0.3:
            continue
        k = loss if row.get("outdoor") is not None else 0
        early, gain = row["first_gain"], row["gain"]
        if k:
            early += _passive_drop(row, first, k)
            gain += _passive_drop(row, total, k)
        fraction = early / gain
        tau = min(
            (0, 5, 10, 15, 20, 30, 45, 60),
            key=lambda t: abs(
                _response(first, t, k) / _response(total, t, k) - fraction
            ),
        )
        samples.append((row["time"], tau))
    return (recent(samples) if len(samples) >= 3 else 0), len(samples)


def _weather_curve(samples):
    """Weighted slope of gross heating power vs outdoor temperature, near the data."""
    if len(samples) < 8:
        return 0
    middle = recent([(t, power) for t, _, power in samples])
    latest = max(t for t, _, _ in samples)
    points = [
        (2 ** ((t - latest) / HALF_LIFE), outdoor, power)
        for t, outdoor, power in samples
        if abs(power - middle) <= middle * 0.6
    ]
    if len(points) < 8:
        return 0
    weight = sum(w for w, _, _ in points)
    mean = sum(w * temp for w, temp, _ in points) / weight
    variance = sum(w * (temp - mean) ** 2 for w, temp, _ in points)
    if variance < 4 * weight:  # Need at least 2 °C of outdoor standard deviation.
        return 0
    slope = sum(w * (temp - mean) * power for w, temp, power in points) / variance
    # Do not learn a weather effect from random differences between cycles.
    average = sum(w * p for w, _, p in points) / weight
    spread = sum(w * (p - average) ** 2 for w, _, p in points)
    if slope**2 * variance <= 0.25 * spread:
        return 0
    return max(-0.2, min(0.2, slope))


def _residual(peaks):
    gain = recent([(r["time"], r["gain"]) for r in peaks]) or 0
    lag = recent([(r["time"], r["lag"]) for r in peaks]) or 0
    return gain, lag if gain > 0 else 0


@dataclass(frozen=True, slots=True)
class ComfortEstimate:
    """One hour of extra cooling and solar gain, before valve constraints."""

    cold: float = 0
    solar: float = 0
    cold_status: str | None = None
    solar_status: str | None = None

    @property
    def offset(self):
        return self.cold - self.solar


@dataclass(frozen=True, slots=True)
class Balance:
    """Fitted at the median outdoor temperature. Without context use net measurements."""

    net: float | None
    power: float | None
    reference: float | None
    slope: float
    loss: float
    tau: float
    inertia_samples: int
    cooling: float | None
    gain: float
    lag: float
    rises: int
    rests: int
    quality: Confidence
    net_quality: Confidence
    cooling_quality: Confidence
    location: tuple | None = None
    profile: dict | None = None
    sunlight: tuple = ()
    offset: int = 0

    def at(self, stamp, watts):
        if not self.profile:
            return self
        sunlight = solar.forecast(self.profile, self.location, stamp, watts)
        return replace(self, sunlight=sunlight) if sunlight != self.sunlight else self

    def sun(self, minute=0):
        slot = (self.offset + minute) // solar.STEP
        return self.sunlight[slot] if slot < len(self.sunlight) else 0

    def later(self, minutes):
        return replace(self, offset=self.offset + minutes) if self.sunlight else self

    @property
    def learned(self):
        return self.rises >= MIN_MATCHES and (self.net or 0) > 0

    def confidence(self, outdoor):
        return self.net_quality if outdoor is None else self.quality

    def after_heat(self, peaks, minutes):
        """Use comparable completed runs only when enough have been observed."""
        if not minutes:
            return self
        similar = [
            p
            for p in peaks
            if minutes / 2 <= p.get("heating_minutes", 0) <= minutes * 2
            and not (self.profile and solar.exposed(p, self.location, self.profile))
        ]
        if len(similar) < MIN_MATCHES:
            return self
        gain, lag = _residual(similar)
        return replace(self, gain=gain, lag=lag)

    def heat(self, outdoor):
        if outdoor is None or self.reference is None:
            return self.net, 0
        # Limit extrapolation far from the reference temperature.
        delta = max(-10, min(10, outdoor - self.reference))
        return self.power + self.slope * delta, self.loss

    def comfort_estimate(self, base, outdoor, irradiance):
        """One hour of extra cooling relative to mild weather, less solar gain."""
        cold = gain = 0
        cold_status = solar_status = None
        if outdoor is None:
            cold_status = "missing"
        elif not self.loss or self.cooling_quality.level == "low":
            cold_status = "learning"
        else:
            cold = max(0, 10 - outdoor) * -expm1(-self.loss)
        if irradiance is None:
            solar_status = "missing"
        elif irradiance and not self.profile:
            solar_status = "learning"
        elif self.sunlight:
            # Compare the same unheated room with and without sunlight.
            shade = self._passive(base, outdoor, 60, None)
            gain = self.coast(base, outdoor, 60) - shade
        return ComfortEstimate(cold, gain, cold_status, solar_status)

    def rates(self, air, outdoor):
        """Instantaneous rates at full output. Never deduct losses from a net fit."""
        power, _ = self.heat(outdoor)
        coefficient = self.loss if self.rests >= MIN_MATCHES else None
        loss = None
        if coefficient is not None and air is not None and outdoor is not None:
            loss = coefficient * max(0, air - outdoor)
        separate = loss is not None and self.reference is not None
        solar_gain = self.sun()
        net = power - loss if separate else power
        return {
            "net": net + solar_gain if net is not None else None,
            **({"solar": solar_gain} if solar_gain else {}),
            "power": power if separate else None,
            "loss": loss,
            "loss_per_10": coefficient * 10 if coefficient is not None else None,
        }

    def _trajectory(self, air, outdoor, elapsed, limit):
        """Use the same integrated balance for training and one-minute forecasts."""
        power, k = self.heat(outdoor)
        full = _response(1, 0, k)
        decay = missing = 0
        if self.tau:
            decay = exp(-1 / self.tau)
            missing = (full - _response(1, self.tau, k)) * exp(-elapsed / self.tau)
        for minute in range(limit):
            loss = k * max(0, air - (outdoor or 0))
            air += power * (full - missing) + (self.sun(minute) - loss) * full
            missing *= decay
            yield air

    def warming(self, air, outdoor, minutes, elapsed):
        for value in self._trajectory(air, outdoor, elapsed, minutes):
            air = value
        return air

    def heating_bias(self, air, outdoor, minutes, gain):
        """Use the forecast trajectory up to the measured end of the rise."""
        whole = int(minutes)
        predicted = self.warming(air, outdoor, whole, 0)
        if minutes > whole:
            following = self.later(whole).warming(predicted, outdoor, 1, whole)
            predicted += (following - predicted) * (minutes - whole)
        return round(predicted - air - gain, 4)

    def projection(self, minutes, air, target, outdoor, elapsed=0, stopped=None):
        """One fixed-setpoint forecast. Index zero is the measured air at dispatch."""
        values = [air]
        if air < target:
            power, _ = self.heat(outdoor)
            if not self.learned or (power or 0) <= 0:
                return None
            for value in self._trajectory(air, outdoor, elapsed, minutes):
                values.append(min(target, value))
                if value >= target:
                    break
            stopped = None
        elif air > target or (stopped is not None and stopped < self.lag):
            if not (self.loss and outdoor is not None or self.cooling):
                return None
        elif not self.learned and not self.sunlight:
            return None
        # The thermostat can maintain a minimum but cannot cancel sunlight.
        if self.sunlight or air > target or (air == target and stopped is not None):
            for minute in range(len(values) - 1, minutes):
                age = stopped + minute if stopped is not None else None
                value = self._passive(values[-1], outdoor, 1, age, self.sun(minute))
                values.append(max(target, value))
                if value <= target and not self.sunlight:
                    break
        # Once the target is reached the thermostat is assumed to maintain it.
        values.extend([target] * (minutes + 1 - len(values)))
        return [round(v, 4) for v in values]

    def warmup(self, air, target, outdoor, elapsed=0, limit=1440):
        """Interpolate the crossing inside the last minute."""
        if air >= target:
            return 0
        power, k = self.heat(outdoor)
        if not power or (
            not self.sunlight and power <= k * max(0, target - (outdoor or 0))
        ):
            return None
        for minute, value in enumerate(self._trajectory(air, outdoor, elapsed, limit)):
            if value > air and value >= target - 1e-10:
                return round(minute + (target - air) / (value - air), 2)
            air = value
        return None

    def _passive(self, air, outdoor, minutes, elapsed, sun=0):
        """Integrate one interval of constant light with no heating request."""
        if elapsed is not None and elapsed < self.lag:
            part = min(minutes, self.lag - elapsed)
            air += self.gain * part / self.lag + sun * part / 60
            minutes -= part
        if self.loss and outdoor is not None:
            loss = self.loss * max(0, air - outdoor)
            return air + (sun - loss) * _response(minutes, 0, self.loss)
        return air + (sun - (self.cooling or 0)) * minutes / 60

    def coast(self, air, outdoor, minutes, elapsed=None):
        for minute in range(0, len(self.sunlight) * solar.STEP, solar.STEP):
            duration = min(minutes, solar.STEP)
            air = self._passive(air, outdoor, duration, elapsed, self.sun(minute))
            minutes -= duration
            if minutes <= 0:
                return air
            if elapsed is not None:
                elapsed += duration
        return self._passive(air, outdoor, minutes, elapsed)

    def cooldown(self, air, target, outdoor, elapsed):
        if air <= target or (outdoor is not None and target <= outdoor):
            return None
        # Beyond the solar horizon the original analytical solution still applies.
        span = len(self.sunlight) * solar.STEP
        for minute in range(span):
            age = elapsed + minute if elapsed is not None else None
            value = self._passive(air, outdoor, 1, age, self.sun(minute))
            if value <= target:
                return round(minute + (air - target) / (air - value), 2)
            air = value
        if elapsed is not None:
            elapsed += span
        lag = max(0, self.lag - elapsed) if elapsed is not None else 0
        air = self._passive(air, outdoor, lag, elapsed)
        if self.loss and outdoor is not None:
            hours = log((air - outdoor) / (target - outdoor)) / self.loss
        elif self.cooling and self.cooling > 0:
            hours = (air - target) / self.cooling
        else:
            return None
        return round(span + lag + 60 * hours, 2)


def _solar_fit(heating, cooling, peaks, observations, location):
    # A cold, shaded reference is essential. Never infer both the losses and
    # a free heat input from the same sunny intervals.
    dark = [r for r in cooling if solar.dark(r, location)]
    losses, checks = _loss(dark)
    if losses:
        k = recent(losses)
        if not k or confidence(losses, k, len(losses), checks).level == "low":
            return None
        profile = solar.learn(observations, location, k, None)
    else:
        rates = [(r["time"], r["rate"]) for r in dark]
        rate = recent(rates)
        if not rate or confidence(rates, rate, len(rates)).level == "low":
            return None
        profile = solar.learn(observations, location, 0, rate)
    if not profile:
        return None
    # Avoid learning the solar contribution a second time as radiator power.
    shaded = [r for r in heating if not solar.exposed(r, location, profile)]
    if heating and sum(r["speed"] > 0 for r in shaded) < MIN_MATCHES:
        return None
    residuals = [r for r in peaks if not solar.exposed(r, location, profile)]
    return shaded, dark, residuals, profile


def fit(heating, cooling, peaks, validation=None, *, observations=None, location=None):
    """Identify loss at rest first, then recover gross input during heating."""
    profile = None
    if observations and location:
        if result := _solar_fit(heating, cooling, peaks, observations, location):
            heating, cooling, peaks, profile = result
    losses, cooling_checks = _loss(cooling)
    loss = recent(losses) if len(losses) >= MIN_MATCHES else 0
    tau, inertia_samples = _inertia(heating, loss)
    net, gross = [], []
    net_checks, gross_checks = [], []
    rises = paired_rises = 0
    for row in heating:
        duration = row["minutes"]
        if duration <= 0:
            continue
        response = _response(duration, tau, 0)
        factor = duration / 60 / response
        margin = _rounding(row, row["gain"])
        rises += row["speed"] > 0
        net.append((row["time"], row["speed"] * factor))
        net_checks.append(
            (margin / response, row.get("net_error"), row.get("net_bias"))
        )
        if row.get("air") is not None and row.get("outdoor") is not None:
            # Replacing lost heat during a stall is not a measured rise.
            paired_rises += row["speed"] > 0
            response = _response(duration, tau, loss)
            gross_checks.append(
                (margin / response, row.get("forecast_error"), row.get("forecast_bias"))
            )
            gross.append(
                (
                    row["time"],
                    row["outdoor"],
                    (row["speed"] * duration / 60 + _passive_drop(row, duration, loss))
                    / response,
                )
            )
    reference = None
    slope = 0
    values = net
    if len(gross) >= MIN_MATCHES:
        reference = recent([(t, temp) for t, temp, _ in gross])
        slope = _weather_curve(gross)
        values = [(t, p - slope * (temp - reference)) for t, temp, p in gross]
    power = recent(values)
    net_speed = recent(net)
    validation = validation or {}
    heat = validation.get("heating")
    # Forecasts made with weather correction cannot validate the fallback model.
    net_quality = confidence(
        net, net_speed, rises, net_checks, heat if reference is None else None
    )
    gain, lag = _residual(peaks)
    return Balance(
        location=location,
        profile=profile,
        net=net_speed,
        power=power,
        reference=reference,
        slope=slope,
        loss=loss,
        tau=tau,
        inertia_samples=inertia_samples,
        cooling=recent([(r["time"], r["rate"]) for r in cooling]),
        gain=gain,
        lag=lag,
        rises=rises,
        rests=len(losses),
        quality=confidence(values, power, paired_rises, gross_checks, heat)
        if reference is not None
        else net_quality,
        net_quality=net_quality,
        cooling_quality=confidence(
            losses, loss, len(losses), cooling_checks, validation.get("cooling")
        ),
    )


def replay_forecasts(history, origins, hours, location=None):
    """Rebuild each curve using only the observations available at its start."""
    curves = []
    previous = None
    for origin in origins:
        stamp = origin["at"] / 1000
        records = tuple(
            [row for row in history.get(name, ()) if row["time"] <= stamp]
            for name in ("heating", "cooling", "peaks", "solar")
        )
        if records != previous:
            model = fit(*records[:3], observations=records[3], location=location)
            previous = records
        balance = model.at(stamp, origin.get("irradiance"))
        curves.append(
            balance.after_heat(records[2], origin.get("heating_minutes")).projection(
                hours * 60,
                origin["air"],
                origin["target"],
                origin.get("outdoor"),
                origin.get("elapsed", 0),
                origin.get("stopped"),
            )
        )
    return curves
