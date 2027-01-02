"""Learn passive gain from sunny hours, indexed by the direction of the sun."""

from collections import defaultdict
from datetime import UTC, datetime
from functools import lru_cache
from math import cos, expm1, radians
from statistics import median

from astral import Observer
from astral.sun import zenith_and_azimuth

STEP = 5  # Minutes, shared by every room at the same location.
HORIZON = 240
MAX_AGE = 15 * 60  # Seconds since the latest irradiance report.
MIN_WATTS = 100
MAX_WATTS = 1600
MAX_GAIN = 1.5  # °C/h


@lru_cache(maxsize=8192)
def _position(location, slot):
    stamp = slot * STEP * 60
    if not 0 <= stamp < 253_402_300_800:
        return None, 0
    instant = datetime.fromtimestamp(stamp, UTC)
    zenith, azimuth = zenith_and_azimuth(Observer(*location), instant)
    if zenith >= 90:
        return None, 0
    return int(azimuth % 360 // 60), cos(radians(zenith))


def position(location, stamp):
    return _position(location, int(stamp // (STEP * 60)))


def dark(row, location):
    end = row["time"]
    start = end - row.get("hours", 1) * 3600
    return all(
        position(location, t)[0] is None for t in (start, (start + end) / 2, end)
    )


def exposed(row, location, sectors):
    """Keep the radiator fit independent of sunny rises, including residual heat."""
    end = row["time"]
    start = row.get("started", end - 1800)
    return any(
        position(location, t)[0] in sectors for t in (start, (start + end) / 2, end)
    )


def learn(rows, location, loss, cooling):
    """Invert the one-hour passive balance, retaining contrary observations too."""
    samples = defaultdict(list)
    for row in rows:
        hours = row["hours"]
        stamp = row["time"] - hours * 1800
        sector, _ = position(location, stamp)
        if sector is None:
            continue
        if loss:
            if row.get("outdoor") is None or row["air"] - row["outdoor"] < 2:
                continue
            # dT/dh = S - k(T - Tout). The observed rate is a signed drop.
            drop = row["rate"] * hours
            gain = loss * (row["air"] - row["outdoor"] - drop / -expm1(-loss * hours))
        else:
            gain = cooling - row["rate"]
        watts = row["irradiance"]
        samples[sector].append((int(stamp // 86400), watts, gain / watts))

    profile = {}
    for sector, points in samples.items():
        days, levels, slopes = zip(*points, strict=True)
        if len(points) < 5 or len(set(days)) < 3:
            continue
        slope = median(slopes)
        # Reject negligible, erratic or implausible responses (e.g. a sunny probe).
        if not 0.1 <= slope * median(levels) <= MAX_GAIN:
            continue
        if sum(abs(v - slope) <= slope * 0.35 for v in slopes) >= 0.75 * len(slopes):
            profile[sector] = slope, max(levels)
    return profile


def forecast(profile, location, stamp, watts):
    """Persist only light measured at dispatch. Never predict brighter sunshine."""
    if not profile or watts is None or not 0 < watts <= MAX_WATTS:
        return ()
    slot = int(stamp // (STEP * 60))
    _, height = _position(location, slot)
    if not height:
        return ()
    gains = []
    for i in range(HORIZON // STEP):
        sector, elevation = _position(location, slot + i)
        slope, limit = profile.get(sector, (0, 0))
        light = min(limit, watts * min(1, elevation / height))
        gains.append(min(MAX_GAIN, slope * light))
    return tuple(gains) if any(gains) else ()
