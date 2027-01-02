"""Thermal learning against timed observations, real HA events and Recorder."""

import asyncio
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from math import ceil, log
from types import SimpleNamespace

import pytest
from benchmark_conditions import room as make_room
from benchmark_conditions import setup_rooms
from homeassistant.components.recorder import get_instance
from homeassistant.core import State
from homeassistant.util import dt as dt_util
from test_integration import request

from custom_components.climate_manager import learning, thermal
from custom_components.climate_manager.config_yaml import _parse, export_yaml
from custom_components.climate_manager.const import OUTDOOR, SOLAR
from custom_components.climate_manager.controller import DEVICE_WAIT
from custom_components.climate_manager.learning import (
    MODE_WAIT,
    _degrees,
    _observe,
    learning_store,
)
from custom_components.climate_manager.thermal import (
    DAY,
    MAX_RECORDS,
    MINUTE,
    Reading,
    RoomModel,
)
from custom_components.climate_manager.validation import validate


def rise(model, day, duration=45):
    """Raise the room from 18 to 20 with a fixed setpoint."""
    model.interrupt()
    end = ceil(duration / 15) * 15
    for t in range(0, end + 1, 15):
        model.observe(
            Reading(day * DAY + t * MINUTE, 18 + 2 * t / duration, 20, t < end)
        )


def test_fixed_setpoint_partial_cycle_and_live_rate():
    m = RoomModel()
    m.observe(Reading(0, 18, 20.5, True))
    m.observe(Reading(14 * MINUTE, 18.28, 20.5, True))
    assert m.summary()["live_heat"]["speed"] is None
    assert not m.summary()["count"]
    assert m.observe(Reading(15 * MINUTE, 18.3, 20.5, True))
    data = m.summary()
    assert data["count"] == 1
    assert data["speed"] == data["live_heat"]["speed"] == 1.2
    assert data["current"] is None
    assert m.observe(Reading(30 * MINUTE, 18.6, 20.5, False))
    data = m.summary()
    assert data["count"] == 1 and not data["live_heat"]
    assert [b["gap"] for b in data["heating"]] == [2, 2.5]
    assert all(
        b["count"] == 1 and b["rate"] == pytest.approx(1.2) for b in data["heating"]
    )
    assert data["recent"][0]["minutes"] == 30


@pytest.mark.parametrize(
    ("minutes", "gain", "rate"),
    [
        (3, 0.1, None),
        (6, 0.5, 5),
        (12, 1, 5),
        (14.99, 0.499, None),
        (14.99, -0.5, None),
        (15, 0.5, 2),
        (15, 0.2, 0.8),
        (15, 0, 0),
        (15, -0.1, -0.4),
    ],
)
def test_first_of_temperature_or_time_thresholds(minutes, gain, rate):
    m = RoomModel()
    m.observe(Reading(0, 18.3, 21, True))
    assert m.observe(Reading(minutes * MINUTE, 18.3 + gain, 21, True)) == (
        rate is not None
    )
    data = m.summary()
    assert data["live_heat"]["speed"] == data["speed"] == rate
    assert data["count"] == int(rate is not None)
    m.observe(Reading(minutes * MINUTE, 18.3 + gain, 21, False))
    assert m.summary()["count"] == int(rate is not None)
    if rate is not None:
        (row,) = data["recent"]
        assert row["minutes"] == minutes
        assert all(b["count"] == 1 and b["rate"] == rate for b in data["heating"])


def test_quick_heat_at_stop_and_later_inertia_are_separate():
    m = RoomModel()
    m.observe(Reading(0, 18.6, 20.5, True))
    m.observe(Reading(3 * MINUTE, 18.7, 20.5, True))
    assert m.observe(Reading(12 * MINUTE, 19.6, 20.5, False))
    m.observe(Reading(25 * MINUTE, 20.8, 20.5, False))
    m.observe(Reading(42 * MINUTE, 20.7, 20.5, False))
    data = m.summary()
    assert data["count"] == 1 and data["speed"] == 5
    assert data["recent"][0]["gain"] == 1 and data["recent"][0]["minutes"] == 12
    assert data["gain"] == 1.2 and data["lag"] == 13
    assert RoomModel(m.history).summary()["speed"] == 5


@pytest.mark.parametrize("stop_report", [True, False])
def test_stop_includes_last_fraction_of_an_already_measured_cycle(stop_report):
    m = RoomModel()
    m.observe(Reading(0, 18, 21, True))
    m.observe(Reading(6 * MINUTE, 18.5, 21, True))
    if not stop_report:
        m.observe(Reading(12 * MINUTE, 18.8, 21, True))
    # The valve can report the stop after the final air report.
    stop = 12 if stop_report else 14
    m.observe(Reading(stop * MINUTE, 18.8, 21, False, air_time=12 * MINUTE))
    (row,) = m.history["heating"]
    assert row["gain"] == 0.8 and row["minutes"] == 12 and row["speed"] == 4
    assert row["rates"] == {"3.0": 5, "2.5": 3}


def test_fast_and_slow_windows_in_same_cycle_use_real_time_only_once():
    m = RoomModel()
    m.observe(Reading(0, 18, 20, True))
    assert m.observe(Reading(6 * MINUTE, 18.5, 20, True))
    assert not m.observe(Reading(7 * MINUTE, 18.5, 20, True, air_time=6 * MINUTE))
    assert m.observe(Reading(10 * MINUTE, 19, 20, True))
    assert not m.observe(Reading(15 * MINUTE, 19, 20, True))
    assert m.observe(Reading(25 * MINUTE, 19.25, 20, True))
    assert m.observe(Reading(30 * MINUTE, 19.75, 20, False))
    (row,) = m.history["heating"]
    # The 1 °C band includes 15 min at 1 °C/h and 2.5 min at 6 °C/h.
    assert row["minutes"] == 30 and row["gain"] == 1.75 and row["speed"] == 3.5
    assert row["rates"] == pytest.approx(
        {"2.0": 5, "1.5": 7.5, "1.0": 30 / 17.5, "0.5": 6}
    )
    assert all(b["count"] == 1 for b in m.summary()["heating"])
    assert not m.summary()["ready"]


def test_air_report_after_time_boundary_can_close_a_second_fast_window():
    m = RoomModel()
    m.observe(Reading(0, 18, 21, True))
    m.observe(Reading(15 * MINUTE - 1, 18, 21, True))
    m.observe(Reading(21 * MINUTE, 19, 21, True))
    (row,) = m.history["heating"]
    assert row["minutes"] == 21 and row["gain"] == 1
    assert row["speed"] == pytest.approx(60 / 21)


def test_short_windows_need_new_air_timestamps_and_independent_runs():
    m = RoomModel()
    for i in range(5):
        start = i * DAY
        m.observe(Reading(start, 18, 19, True))
        assert not m.observe(Reading(start, 18.5, 19, True))
        assert m.summary()["live_heat"]["speed"] is None
        m.observe(Reading(start + 5 * MINUTE, 18.5, 19, True))
        m.observe(Reading(start + 10 * MINUTE, 19, 19, False))
        assert m.summary()["count"] == i + 1
        assert m.summary()["learned"] == (i == 4)
        assert m.summary()["ready"] == (i == 4)
    assert m.predict(Reading(6 * DAY, 18, 19, False)) == 10


def test_irregular_sampling_crosses_several_bands_and_interpolates():
    m = RoomModel()
    for t in (0, 7, 17, 26, 34):
        m.observe(Reading(t * MINUTE, 18 + t / 15, 20, True))
    data = m.summary()
    assert data["count"] == 1
    assert data["speed"] == 4
    assert data["recent"][0]["minutes"] == 30
    assert [b["gap"] for b in data["heating"]] == [0.5, 1, 1.5, 2]
    assert len({round(b["rate"], 6) for b in data["heating"]}) == 1


@pytest.mark.parametrize("step", [5, 15])
def test_plateau_keeps_the_rise_and_does_not_inflate_preheat(step):
    model = RoomModel()
    for day in range(5):
        start = day * DAY
        for minute in range(0, 121, step):
            air = min(18.9, 18.6 + minute * 0.02)
            model.observe(Reading(start + minute * MINUTE, air, 19, minute < 120))
            if minute == 30:
                assert not model.summary()["holding"]
            if minute == 45:
                data = model.summary()
                assert data["holding"] and data["current"] is data["live_heat"] is None
                assert data["recent"][-1]["minutes"] == 15
        data = model.summary()
        assert not data["holding"] and data["count"] == day + 1
        assert data["speed"] == data["heating"][0]["rate"] == 1.2
        assert data["recent"][-1]["gain"] == 0.3
        assert data["learned"] == (day == 4)
    assert model.predict(Reading(6 * DAY, 18.9, 19, False)) == 5


@pytest.mark.parametrize(
    ("temperatures", "holding"),
    [
        ((18.8, 18.9, 18.8), True),
        ((19.1, 19.2, 19.1), True),
        ((18.79, 18.8, 18.8), False),
        ((18.8, 18.91, 18.8), False),
        ((18.9, 18.8, 19.0), False),
    ],
)
def test_maintenance_requires_the_whole_range_to_be_stable(temperatures, holding):
    model = RoomModel()
    for minute, air in zip((0, 10, 30), temperatures, strict=True):
        model.observe(Reading(minute * MINUTE, air, 19, True))
    assert model.summary()["holding"] is holding
    if holding:
        assert not model.history["heating"]
        model.observe(Reading(35 * MINUTE, temperatures[-1], 19, False))
        assert not model.history["heating"]
    else:
        assert model.summary()["recent"][0]["minutes"] == 30


def test_maintenance_requires_fresh_readings_and_a_constant_target():
    model = RoomModel()
    model.observe(Reading(0, 18.9, 19, True))
    model.observe(Reading(15 * MINUTE, 18.9, 19.1, True))
    model.observe(Reading(30 * MINUTE, 18.9, 19.1, True))
    model.observe(Reading(45 * MINUTE, 18.9, 19.1, True, air_time=30 * MINUTE))
    assert not model.summary()["holding"]
    model.observe(Reading(46 * MINUTE, 18.9, 19.1, True))
    assert model.summary()["holding"]
    assert model.summary()["recent"][0]["minutes"] == 15
    model.observe(Reading(47 * MINUTE, 18.9, 20, True))
    assert not model.summary()["holding"]
    model.observe(Reading(53 * MINUTE, 19.4, 20, False))
    (row,) = model.history["heating"]
    assert row["minutes"] == 21 and row["gain"] == 0.5


def test_short_near_target_cycle_uses_the_probe_time_even_if_stop_arrives_late():
    model = RoomModel()
    model.observe(Reading(0, 18.8, 19, True))
    model.observe(Reading(20 * MINUTE, 18.9, 19, True))
    model.observe(Reading(31 * MINUTE, 18.9, 19, False, air_time=20 * MINUTE))
    (row,) = model.history["heating"]
    assert row["minutes"] == 20 and row["speed"] == 0.3


def test_rise_between_boundaries_and_resumption_do_not_split_the_cycle():
    model = RoomModel()
    for minute, air in [(0, 18.3), (8, 18.8), (13, 18.95), (29, 18.95), (43, 18.95)]:
        model.observe(Reading(minute * MINUTE, air, 19, True))
    (row,) = model.history["heating"]
    assert model.summary()["holding"]
    assert row["speed"] == 3 and row["minutes"] == 13
    assert row["rates"] == pytest.approx({"1.0": 3.75, "0.5": 0.45 * 60 / 9.8})
    model.observe(Reading(50 * MINUTE, 18.4, 19, True))
    assert not model.summary()["holding"]
    model.observe(Reading(60 * MINUTE, 18.9, 19, False))
    (row,) = model.history["heating"]
    assert row["minutes"] == 23 and row["gain"] == 1.15
    assert row["speed"] == 3


def test_one_vote_per_cycle_including_plateaus_and_losses_over_four_hours():
    m = RoomModel()
    for t in range(0, 301, 15):
        m.observe(Reading(t * MINUTE, 18 if t == 0 else 18.1, 20, True))
    data = m.summary()
    assert data["count"] == data["heating"][0]["count"] == 1
    assert data["speed"] == 0.02 and data["recent"][0]["minutes"] == 300
    m.observe(Reading(315 * MINUTE, 17.9, 20, False))
    assert m.summary()["speed"] < 0
    assert m.predict(Reading(320 * MINUTE, 18, 20, False)) is None


def test_freshness_stale_clock_and_unconfirmed_activity():
    m = RoomModel()
    for t in range(0, 41, 5):
        m.observe(Reading(t * MINUTE, 18, 20, True, air_time=0))
    assert not m.summary()["count"] and not m.summary()["live_heat"]["minutes"]
    m.observe(Reading(42 * MINUTE, 18.7, 20, True))
    assert m.summary()["speed"] == 1
    assert m.summary()["recent"][0]["minutes"] == 30
    m.observe(Reading(44 * MINUTE, 19, 20, None))
    assert not m.summary()["activity_known"] and not m.heating
    m.observe(Reading(60 * MINUTE, 19.5, 20, True))
    m.observe(Reading(110 * MINUTE, 20, 20, True))
    assert m.summary()["count"] == 1
    assert not m.observe(Reading(109 * MINUTE, 18, 20, True))
    assert m.previous.air == 20


def test_change_of_target_and_acknowledgement_are_not_new_cycles():
    m = RoomModel()
    m.observe(Reading(0, 18, 20, True))
    m.observe(Reading(15 * MINUTE, 18.25, 20, True))
    m.interrupt(pending=True)
    m.observe(Reading(20 * MINUTE, 18.5, 21, True))
    m.observe(Reading(35 * MINUTE, 18.75, 21, True))
    m.observe(Reading(40 * MINUTE, 19, 20, True))
    m.observe(Reading(55 * MINUTE, 19.25, 20, False))
    (row,) = m.history["heating"]
    assert row["gain"] == 0.75 and row["minutes"] == 45
    assert row["rates"] == {"1.0": 1, "2.0": 1, "2.5": 1}
    m.observe(Reading(56 * MINUTE, 19.25, 20, True))
    m.observe(Reading(71 * MINUTE, 19.5, 20, True))
    assert m.summary()["count"] == 2


def test_stale_wall_probe_during_acknowledgement_ends_the_old_cycle():
    model = RoomModel()
    model.observe(Reading(0, 18, 20, True))
    model.observe(Reading(15 * MINUTE, 18.5, 20, True))
    model.observe(Reading(55 * MINUTE, 18.5, 20, True, air_time=15 * MINUTE))
    model.interrupt(pending=True)
    model.observe(Reading(61 * MINUTE, 19, 21, True))
    model.observe(Reading(73 * MINUTE, 19.5, 21, False))
    assert [row["minutes"] for row in model.history["heating"]] == [15, 12]


def test_plateau_is_not_ignored_and_a_loss_covers_each_crossed_band():
    m = RoomModel()
    for t, air in [(0, 18.75), (15, 18.75), (30, 19), (45, 18.25)]:
        m.observe(Reading(t * MINUTE, air, 20, True))
    # +0.25 °C over 30 min, then −0.5 °C over 10 min and −0.25 °C over 5 min.
    (row,) = m.history["heating"]
    assert row["rates"] == {"1.5": -0.375, "2.0": -3}
    assert row["speed"] == pytest.approx(-2 / 3)


@pytest.mark.parametrize("delay,cycles", [(5, 1), (60, 2)])
def test_recorder_and_live_samples_only_share_a_continuous_cycle(delay, cycles):
    past = RoomModel()
    past.observe(Reading(0, 18, 20, True))
    past.observe(Reading(15 * MINUTE, 18.25, 20, True))
    current = RoomModel()
    start = (15 + delay) * MINUTE
    current.observe(Reading(start, 18.5, 20, True))
    current.prepend(past, heating_only=True)
    current.observe(Reading(start + 15 * MINUTE, 18.75, 20, True))
    assert current.summary()["count"] == cycles


def test_partial_history_does_not_require_every_half_degree():
    m = RoomModel()
    for day in range(5):
        m.observe(Reading(DAY * day, 18, 20, True))
        m.observe(Reading(DAY * day + 15 * MINUTE, 18.5, 20, False))
    assert m.summary()["learned"] and m.summary()["ready"]
    assert m.predict(Reading(6 * DAY, 18, 20, False)) == 60
    for day in range(6, 11):
        m.observe(Reading(DAY * day, 19.5, 20, True))
        m.observe(Reading(DAY * day + 15 * MINUTE, 20, 20, False))
    assert m.summary()["ready"]
    assert m.predict(Reading(12 * DAY, 19.7, 20, False)) == 9
    assert m.predict(Reading(12 * DAY, 18, 20, False)) == 60


def test_new_report_required_to_time_cooling():
    m = RoomModel()
    for t, air, report in [(0, 20, 0), (30, 20, 30), (60, 19.8, 60), (90, 19.8, 60)]:
        m.observe(Reading(t * MINUTE, air, 18, False, 4, air_time=report * MINUTE))
    assert not m.summary()["rests"]
    m.observe(Reading(105 * MINUTE, 19.5, 18, False, 4))
    assert m.summary()["cooling"] == 0.4


def test_stale_wall_probe_cannot_bridge_a_cooling_window():
    model = RoomModel()
    # The room sensor stops reporting just as the first cooling window begins.
    for t, report in [(0, 0), (30, 30), (60, 30), (75, 30), (76, 76), (90, 90)]:
        air = 20 if report <= 30 else 19.5
        model.observe(Reading(t * MINUTE, air, 18, False, 4, air_time=report * MINUTE))
    assert model.summary()["rests"] == 0
    for t in (106, 136, 166):
        model.observe(Reading(t * MINUTE, 19.5 if t < 166 else 19, 18, False, 4))
    assert model.summary()["cooling"] == 0.5


def test_estimate_uses_effective_power_and_recalculates_at_each_reading():
    m = RoomModel()
    for day in range(5):
        for t, air in [(0, 18), (15, 19), (30, 19.5), (45, 19.75), (60, 20)]:
            m.observe(Reading(day * DAY + t * MINUTE, air, 20, t < 60))
        assert m.summary()["ready"] == (day == 4)
    point = Reading(6 * DAY, 18.75, 20, True)
    # Net input of 2 °C/h without a probe outside. The charts are descriptive.
    assert m.predict(point) == 37.5
    m.observe(point)
    assert m.summary()["current"] == dict(
        minutes=37.5, arrival=6 * DAY + 37.5 * MINUTE, matches=5, confidence="medium"
    )
    m.observe(Reading(6 * DAY + 12 * MINUTE, 19.2, 20, True))
    assert m.summary()["current"]["minutes"] == 24
    m.observe(Reading(6 * DAY + 13 * MINUTE, 19.2, 22, True))
    assert m.summary()["current"]["minutes"] == 84


def test_cooling_forecast_uses_exponential_loss_across_band_boundaries():
    m = RoomModel()
    m.history["cooling"] = [
        {"time": i, "air": air, "outdoor": 5, "rate": rate}
        for air, rate, count in [(21, 0.5, 10), (20, 0.25, 5)]
        for i in range(count)
    ]
    t = DAY
    m.observe(Reading(t, 21, 21, True, 5))
    m.observe(Reading(t + MINUTE, 21, 19.5, False, 5, air_time=t))
    # Median k inferred from the 16 -> 15.5 °C indoor/outdoor difference.
    k = log(16 / 15.5)
    minutes = round(60 * log(16 / 14.5) / k, 2)
    assert m.summary()["current"] == dict(
        minutes=minutes,
        matches=15,
        confidence="high",
        arrival=t + (1 + minutes) * MINUTE,
    )
    assert m.predict(m.previous) == 0
    m.observe(Reading(t + 10 * MINUTE, 20.8, 19.5, False, 5))
    assert m.summary()["current"]["minutes"] == round(60 * log(15.8 / 14.5) / k, 2)
    m.observe(Reading(t + 11 * MINUTE, 20.8, 20, False, 5))
    assert m.summary()["current"]["minutes"] == round(60 * log(15.8 / 15) / k, 2)
    m.observe(Reading(t + 12 * MINUTE, 20, 20, False, 5))
    assert m.summary()["current"] is None


def test_cooling_uses_only_paired_indoor_outdoor_samples_to_identify_loss():
    m = RoomModel()
    m.history["cooling"] = [
        {"time": i, "air": 19, "outdoor": 3.5, "rate": 0.4} for i in range(5)
    ] + [{"time": i, "rate": 0.2} for i in range(5, 15)]
    m.observe(Reading(DAY, 18.7, 18, False, 3.5))
    assert m.summary(compact=True)["cooling_down"]
    k = log(15.5 / 15.1)
    assert m.summary()["model"]["loss"] == pytest.approx(k)
    for minute, air in enumerate((18.7, 18.5)):
        m.observe(Reading(DAY + minute * MINUTE, air, 18, False, 3.5))
        duration = round(60 * log((air - 3.5) / 14.5) / k, 2)
        assert m.summary()["current"] == dict(
            minutes=duration,
            matches=5,
            confidence="medium",
            arrival=DAY + (minute + duration) * MINUTE,
        )
    m.observe(Reading(DAY + 2 * MINUTE, 18, 18, False, 3.5))
    assert not m.summary()["cooling_down"] and m.summary()["current"] is None


def test_cooling_forecast_requires_a_possible_path_and_positive_rates():
    m = RoomModel()
    m.observe(Reading(0, 21, 19, False, 5))
    assert m.summary()["current"] is None
    rows = m.history["cooling"]
    rows.append({"time": 0, "air": 21, "outdoor": 5, "rate": 0.5})
    assert m.summary()["current"]["minutes"] == 240
    assert m.summary()["current"]["confidence"] == "low"
    rows.extend({"time": i, "air": 20, "outdoor": 5, "rate": 0} for i in range(1, 6))
    assert m.summary()["current"] is None
    rows[:] = [{"time": 0, "air": 21, "outdoor": 19, "rate": 0.2}]
    m.observe(Reading(1, 21, 19, False, 19))
    assert m.summary()["current"] is None
    m.observe(Reading(2, 21, 20, False, 19))
    assert m.summary()["current"]["minutes"] == 300
    m.observe(Reading(3, 21, 20, True, 19))
    assert m.summary()["current"] is None
    m.observe(Reading(4, 21, 20, None, 19))
    assert m.summary()["current"] is None


def test_cooling_without_outdoor_uses_positive_median_with_low_confidence():
    m = RoomModel()
    m.observe(Reading(0, 20, 20, False))
    m.observe(Reading(60, 20, 19, False, air_time=0))
    assert m.summary()["current"] is None
    m.history["cooling"] = [{"time": i, "rate": 0.25} for i in range(10)]
    assert m.summary()["current"] == dict(
        minutes=240, matches=10, confidence="low", arrival=241 * MINUTE
    )
    for t, air in [(30, 20), (60, 20), (90, 20.5)]:
        m.observe(Reading(t * MINUTE, air, 19, False))
    assert m.summary()["external_gain"]
    assert m.summary()["current"] is None
    m.interrupt("Fenêtre ouverte")
    assert m.summary()["current"] is None


def test_weighted_median_dispersion_and_independent_cycles():
    m = RoomModel()
    for day in range(3):
        rise(m, day, 60)
    rise(m, 63, 30)
    assert m.summary()["speed"] == 4
    assert not m.summary()["ready"]
    rise(m, 64, 30)
    assert m.summary()["ready"]
    for day in range(65, 70):
        rise(m, day, 30)
    assert all(b["confidence"] == "high" for b in m.summary()["heating"])
    noisy = RoomModel()
    for day, duration in enumerate([15, 30, 45, 75, 90]):
        rise(noisy, day, duration)
    noisy.observe(Reading(6 * DAY, 18, 20, True))
    assert noisy.summary()["current"]["confidence"] == "low"
    assert noisy.predict(noisy.previous) is None


def test_stalled_heating_cannot_complete_learning_after_restart():
    model = RoomModel()
    for day, air in enumerate([16.6] * 22 + [16.2] * 11):
        model.observe(Reading(day * DAY, air, 17, True))
        model.observe(Reading(day * DAY + 15 * MINUTE, air, 17, False))

    saved = deepcopy(model.history)
    restored = RoomModel(saved)
    data = restored.summary()
    assert data["speed"] == 0
    assert [(b["count"], b["rate"]) for b in data["heating"]] == [(22, 0), (11, 0)]
    assert all(b["rises"] == 0 for b in data["heating"])
    for compact in (True, False):
        status = restored.summary(compact=compact)
        assert not status["learned"] and not status["ready"]
    assert restored.predict(Reading(34 * DAY, 16.7, 17, False)) is None
    assert restored.history == saved


@pytest.mark.parametrize("gain", [0, -0.1])
def test_only_rises_qualify_for_learning_and_anticipation(gain):
    model = RoomModel()
    for day in range(5):
        model.observe(Reading(day * DAY, 18.6, 19, True))
        model.observe(
            Reading(
                day * DAY + 15 * MINUTE, 18.6 + (gain if day == 0 else 0.2), 19, False
            )
        )
    point = Reading(7 * DAY, 18.8, 19, False)
    assert model.summary()["speed"] == 0.8
    assert model.summary()["heating"][0]["rises"] == 4
    assert not model.summary()["learned"] and not model.summary(compact=True)["ready"]
    assert model.predict(point) is None
    model.observe(Reading(5 * DAY, 18.6, 19, True))
    model.observe(Reading(5 * DAY + 15 * MINUTE, 18.8, 19, False))
    assert model.summary()["learned"] and model.summary(compact=True)["ready"]
    assert model.predict(point) == 15
    # Keep the stalls in the median even once five real rises exist.
    for day in range(8, 15):
        model.observe(Reading(day * DAY, 18.6, 19, True))
        model.observe(Reading(day * DAY + 15 * MINUTE, 18.6 + gain, 19, False))
    assert model.summary()["speed"] <= 0
    assert not model.summary()["learned"] and not model.summary(compact=True)["learned"]


def test_positive_last_band_alone_cannot_validate_zero_overall_speed():
    model = RoomModel()
    for day in range(11):
        air = 16.6 if day < 5 else 16.2
        model.observe(Reading(day * DAY, air, 17, True))
        model.observe(
            Reading(day * DAY + 15 * MINUTE, 16.8 if day < 5 else air, 17, False)
        )
    data = model.summary()
    assert data["heating"][0]["rises"] == 5
    assert data["speed"] == 0 and not data["learned"] and not data["ready"]
    assert not model.summary(compact=True)["learned"]
    assert model.predict(Reading(12 * DAY, 16.7, 17, False)) is None


def test_learning_survives_falling_confidence_and_restart():
    model = RoomModel()
    for day, rate in enumerate((0.07, 0.14, 0.15, 0.16, 0.3, 0.04, 0.4, 0.07, 0.25)):
        start = day * DAY
        model.observe(Reading(start, 18.8, 19, True))
        model.observe(Reading(start + 15 * MINUTE, 18.8 + rate / 4, 19, False))
        if day == 4:
            assert model.summary()["ready"]
        if day >= 4:
            assert model.summary()["learned"]

    restored = RoomModel(json.loads(json.dumps(model.history)))
    for compact in (True, False):
        status = restored.summary(compact=compact)
        assert status["count"] == 9 and status["learned"] and not status["ready"]
    point = Reading(9 * DAY, 18.9, 19, True)
    restored.observe(point)
    assert restored.summary()["speed"] == 0.15
    assert restored.summary()["current"]["confidence"] == "low"
    assert restored.predict(point) is None


def test_forecast_longer_than_four_hours_is_visible_but_cannot_control():
    m = RoomModel()
    for day in range(5):
        rise(m, day, 300)
    m.observe(Reading(6 * DAY, 18, 20, True))
    assert m.summary()["current"]["minutes"] == pytest.approx(300, abs=0.01)
    assert m.predict(m.previous) is None


def test_solar_and_multi_room_outlier_does_not_dominate_regular_cycles():
    m = RoomModel()
    for day in range(5):
        rise(m, day, 60)
    rise(m, 5, 15)
    assert m.summary()["speed"] == 2
    assert m.predict(Reading(7 * DAY, 18, 20, False)) == 60


def test_alarm_uses_only_completed_cycles_and_fresh_air_readings():
    m = RoomModel()
    for day in range(5):
        rise(m, day)
    t = 6 * DAY
    m.observe(Reading(t, 18, 20, True))
    m.observe(Reading(t + 30 * MINUTE, 18, 20, True, air_time=t))
    assert not m.slow_heating
    m.observe(Reading(t + 31 * MINUTE, 18, 20, True))
    assert m.slow_heating == "slow"
    m.observe(Reading(t + 32 * MINUTE, 18.2, 20, True))
    assert not m.slow_heating
    m.observe(Reading(t + 33 * MINUTE, 18.2, 20, False))
    assert not m.check


@pytest.mark.parametrize("target,overshoot", [(20, 0.2), (18, None)])
def test_stop_peak_and_cooling_after_settling(target, overshoot):
    m = RoomModel()
    m.observe(Reading(0, 19.5, 20, True))
    for t, air in [(10, 19.9), (25, 20.2), (40, 20), (70, 19.9), (100, 19.7)]:
        m.observe(Reading(t * MINUTE, air, target, False, 5))
    data = m.summary()
    assert data["gain"] == 0.3 and data["lag"] == 15 and data["overshoot"] == overshoot
    assert data["cooling"] == data["cooling_now"] == 0.3
    assert data["cooling_by_gap"][0]["gap"] == 15
    assert not data["count"]
    for t, air in [(130, 19.9), (160, 20.3)]:
        m.observe(Reading(t * MINUTE, air, target, False, 4))
    data = m.summary()
    assert data["external_gain"] and data["rests"] == 1 and data["cooling_now"] is None
    for t in (190, 220):
        m.observe(Reading(t * MINUTE, 20.3, target, False, 4))
    data = m.summary()
    assert not data["external_gain"] and data["rests"] == 2
    assert data["cooling_now"] == 0


def test_missing_outdoor_does_not_block_indoor_observation_or_invent_a_band():
    m = RoomModel()
    for t, air in [(0, 21), (30, 20.9), (65, 20.6), (105, 20.4)]:
        m.observe(Reading(t * MINUTE, air, 18, False))
    assert m.summary()["cooling"] == 0.4 and m.summary()["cooling_by_gap"] == []
    assert m.summary()["peaks"] == 0


def test_bounded_history_round_trip_and_malformed_records():
    m = RoomModel()
    for day in range(MAX_RECORDS + 3):
        rise(m, day)
    stored = json.loads(json.dumps(m.history, allow_nan=False))
    assert len(stored["heating"]) == MAX_RECORDS
    assert stored["heating"][0]["started"] == 3 * DAY
    assert RoomModel(stored).history == stored
    stored["heating"][0]["rates"] = {"-1": 1}
    stored["heating"][1]["rates"] = {"0.5": float("inf")}
    stored["heating"][2]["rates"] = None
    stored["cooling"] = [None, {"time": 1, "rate": 0.1, "outdoor": "?", "air": 20}]
    stored["peaks"] = [{"time": 1, "gain": 0.2, "lag": 7, "overshoot": []}]
    data = RoomModel(stored).summary()
    assert data["count"] == MAX_RECORDS - 3 and not data["rests"] and not data["peaks"]


def test_outdoor_optional_and_legacy_config_import():
    old = {"common_rules": [], "rooms": []}
    config = {**old, OUTDOOR: "sensor.garden"}
    assert _parse(export_yaml(old)) == old
    assert _parse(export_yaml(config)) == config
    sunlight = {**config, SOLAR: "sensor.sunlight"}
    assert _parse(export_yaml(sunlight)) == sunlight
    with pytest.raises(ValueError):
        validate({**old, SOLAR: "sun.sun"})
    legacy = {**config, "water_temperature_sensor": "sensor.flow"}
    with pytest.raises(ValueError):
        _parse(export_yaml(legacy))
    with pytest.raises(ValueError):
        validate(legacy)
    with pytest.raises(ValueError):
        validate({**old, OUTDOOR: "climate.home"})
    assert _degrees("41", "°F") == 5 and _degrees("312.15", "K") == 39
    for value, unit in (("bad", "°C"), ("inf", None), ("nan", None), ("50", "%")):
        assert _degrees(value, unit) is None


def sample(model, minute, air, *, action="heating", target=20, age=0, **flags):
    stamp = DAY + minute * MINUTE
    climate = State(
        "climate.room",
        "heat",
        {"temperature": target, "current_temperature": air, "hvac_action": action},
        last_updated=datetime.fromtimestamp(stamp - age * MINUTE, UTC),
    )
    return _observe(
        model,
        {"climate": climate.entity_id, "contacts": []},
        {},
        {climate.entity_id: climate}.get,
        stamp,
        {"target": target, "actual": target, "manual": False, **flags},
    )


@pytest.mark.parametrize(
    "change",
    [
        {"action": "idle"},
        {"action": None},
        {"target": 21},
        {"pending": True},
        {"actual": 19},
        {"fault": True},
        {"manual": True},
        {"enabled": False},
        {"age": 46},
        {"contact": "Fenêtre ouverte"},
        {"error": DEVICE_WAIT, "wait_reason": "device"},
    ],
)
def test_unconfirmed_interval_is_never_bridged_during_mode_wait(change):
    m = RoomModel()
    sample(m, 0, 18)
    sample(m, 4, 18.3, error=MODE_WAIT, wait_reason="mode")
    assert m.heating is not None
    sample(m, 4.5, 18.4, **{"error": MODE_WAIT, "wait_reason": "mode", **change})
    assert m.heating is None
    sample(m, 5, 18.5)
    assert m.heating.start.time == DAY + 5 * MINUTE
    assert m.summary()["count"] == 0


def test_mode_change_does_not_consume_heat_before_confirmation():
    m = RoomModel()
    sample(m, 0, 18)
    sample(m, 5, 18.5, error=MODE_WAIT, wait_reason="mode")
    assert not m.summary()["count"] and not m.summary()["observing"]
    sample(m, 6, 18.6)
    assert m.summary()["speed"] == 6 and m.summary()["count"] == 1
    sample(m, 8, 18.7, error=MODE_WAIT, wait_reason="mode")
    sample(m, 9, 18.8, target=21, pending=True)
    assert not m.heating
    assert m.pause_reason == "Confirmation de la consigne en attente"
    sample(m, 10, 19, target=21)
    assert m.heating.start.time == DAY + 10 * MINUTE


def test_hold_rechecks_activity_before_resuming_and_preserves_a_continuous_rest():
    m = RoomModel()
    sample(m, 0, 18)
    sample(m, 4, 18.3, error=MODE_WAIT, wait_reason="mode")
    sample(m, 5, 18.5, action="idle")
    assert not m.summary()["count"]
    rest = m.rest
    sample(m, 15, 18.6, action="idle", error=MODE_WAIT, wait_reason="mode")
    sample(m, 16, 18.6, action="idle")
    assert m.rest is rest and not m.pause_reason


@pytest.mark.asyncio
async def test_same_target_common_rule_does_not_pause_learning(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass) + [make_room(7)]
    for item in rooms:
        item["rules"] = []
        item["profiles"]["away"]["temperature"] = 18
        hass.states.async_set(
            item["climate"],
            "heat",
            {
                "temperature": 18,
                "current_temperature": 17.7,
                "hvac_action": "heating",
                "hvac_modes": ["heat", "off"],
                "supported_features": 1,
            },
        )
    hass.states.async_set("input_select.mode", "Présent")
    await manager.replace(
        0,
        {
            "rooms": rooms,
            "common_rules": [
                {
                    "nom": "Absence",
                    "conditions": [
                        {
                            "condition": "state",
                            "entity_id": "input_select.mode",
                            "state": "Absent",
                        }
                    ],
                    "targets": {room["id"]: "away" for room in rooms},
                }
            ],
        },
    )
    await hass.async_block_till_done()

    learning = manager.learning
    start = dt_util.utcnow().timestamp() - 12 * MINUTE
    for model in learning.models.values():
        for day in range(7):
            rise(model, day)
        model.observe(Reading(start, 16.7, 18, True))
        model.observe(Reading(start + 6 * MINUTE, 17.2, 18, True))
    hass.states.async_set("input_select.mode", "Absent")
    await hass.async_block_till_done()
    assert all(not status["fault"] for status in manager.ctrl.status.values())
    for data in learning.summary().values():
        assert data["observing"] and data["pause_reason"] is None
        assert data["started"] == start and data["count"] == 8 and data["ready"]
        assert data["recent"][-1]["gain"] == 1
        assert data["live_heat"]["minutes"] == pytest.approx(12, abs=0.1)


@pytest.mark.asyncio
async def test_live_observation_is_separate_from_commands(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    first = rooms[0]
    key = first["id"]
    for room in rooms:
        room["rules"] = []
    first.update(temperature_sensor="sensor.wall", contacts=["binary_sensor.window"])
    thermostat = first["climate"]
    attrs = dict(
        hass.states.get(thermostat).attributes,
        current_temperature=18.7,
        hvac_action="idle",
    )
    hass.states.async_set(thermostat, "heat", attrs)
    other = rooms[1]["climate"]
    hass.states.async_set(
        other, "heat", {**hass.states.get(other).attributes, "hvac_action": "heating"}
    )
    hass.states.async_set("binary_sensor.window", "off")
    hass.states.async_set("sensor.wall", "18")
    hass.states.async_set("sensor.garden", "41", {"unit_of_measurement": "°F"})
    orders = []

    async def record(call):
        orders.append(dict(call.data))

    hass.services.async_register("climate", "set_temperature", record)
    config = {
        **manager.config,
        "rooms": rooms,
        OUTDOOR: "sensor.garden",
    }
    await manager.replace(0, config)
    await hass.async_block_till_done()
    model = manager.learning.models[key]
    assert model.previous.air == 18
    assert model.previous.outdoor == 5
    ctrl = manager.ctrl
    await manager.replace(manager.revision, {**config, OUTDOOR: ""})
    await hass.async_block_till_done()
    assert manager.ctrl is ctrl and model.previous.outdoor is None
    await manager.replace(manager.revision, config)
    await hass.async_block_till_done()
    assert manager.ctrl is ctrl
    assert not orders
    await manager.set_temperature(key, "idle", 20)
    await hass.async_block_till_done()
    assert model.heating is None
    assert len(orders) == 1 and orders[0]["temperature"] == 20
    assert ctrl.status[key]["pending"]
    assert model.pause_reason == "Confirmation de la consigne en attente"
    await manager.replace(
        manager.revision, {**manager.config, OUTDOOR: "sensor.garden2"}
    )
    await hass.async_block_till_done()
    assert manager.ctrl is ctrl and ctrl.status[key]["pending"] and len(orders) == 1
    attrs.update(temperature=20, hvac_action="heating")
    hass.states.async_set(thermostat, "heat", attrs)
    await hass.async_block_till_done()
    assert model.heating and model.heating.start.target == 20
    baseline = model.previous
    hass.states.async_set(
        other, "heat", {**hass.states.get(other).attributes, "hvac_action": "idle"}
    )
    await hass.async_block_till_done()
    assert model.previous is baseline
    hass.states.async_set("sensor.wall", "unavailable")
    await hass.async_block_till_done()
    assert not model.heating and not model.previous
    assert model.pause_reason == "Température ambiante indisponible"
    hass.states.async_set("sensor.wall", "19.2")
    await hass.async_block_till_done()
    assert model.previous.air == 19.2 and model.pause_reason is None
    await ctrl.async_enable(False)
    await hass.async_block_till_done()
    assert model.pause_reason == "Pilotage global désactivé"
    await ctrl.async_enable(True)
    await hass.async_block_till_done()
    assert model.pause_reason is None
    hass.states.async_set("binary_sensor.window", "on")
    await hass.async_block_till_done()
    assert not model.previous and model.pause_reason
    hass.states.async_set("binary_sensor.window", "off")
    await hass.async_block_till_done()
    await manager.ctrl.async_mode(key, True)
    await hass.async_block_till_done()
    assert not model.previous and model.pause_reason == "Pilotage manuel"
    assert len(orders) == 1
    for i, m in enumerate(manager.learning.models.values()):
        rise(m, 1, 35 + i)
    other_model = manager.learning.models["room_1"]
    other_model.observe(Reading(2 * DAY, 19.9, 18, False))
    other_model.observe(Reading(2 * DAY + MINUTE, 19.9, 20, True))
    await request(hass, "reset_learning", room_id=key, revision=manager.revision)
    assert not manager.learning.summary()[key]["count"]
    assert manager.learning.summary()["room_1"]["recent"][0]["minutes"] == 36
    assert len(orders) == 1 and manager.ctrl.status[key]["manual"]
    assert await hass.config_entries.async_reload(entry.entry_id)
    manager = entry.runtime_data
    assert not manager.learning.summary()[key]["count"]
    assert manager.learning.summary()["room_1"]["recent"][0]["minutes"] == 36
    assert manager.learning.replay is None
    revised = {
        **manager.config,
        "rooms": [{**r, "name": "Nom " + r["id"]} for r in manager.config["rooms"]],
    }
    await manager.replace(manager.revision, revised)
    await hass.async_block_till_done()
    assert manager.learning.summary()["room_1"]["count"] == 1
    revised = {
        **revised,
        "rooms": [{**r, "temperature_sensor": "sensor.wall"} for r in revised["rooms"]],
    }
    await manager.replace(manager.revision, revised)
    await hass.async_block_till_done()
    assert manager.learning.summary()["room_1"]["count"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("observe", [False, True])
async def test_same_orders_without_history(climate_server, monkeypatch, observe):
    """Same real state changes and expected commands with or without the observer."""
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    if not observe:
        monkeypatch.setattr(manager.learning, "sample", lambda *args: None)
    rooms = setup_rooms(hass)[:1]
    rooms[0].update(rules=[])
    entity = rooms[0]["climate"]
    attrs = {
        **hass.states.get(entity).attributes,
        "current_temperature": 17,
        "hvac_action": "heating",
    }
    hass.states.async_set(entity, "heat", attrs)
    orders = []

    async def record(call):
        orders.append((call.service, call.data.get("temperature")))

    hass.services.async_register("climate", "set_temperature", record)
    hass.services.async_register("climate", "set_hvac_mode", record)
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await hass.async_block_till_done()
    for target in (19, 18):
        await manager.set_temperature("room_0", "idle", target)
        await hass.async_block_till_done()
        hass.states.async_set(entity, "heat", {**attrs, "temperature": target})
        await hass.async_block_till_done()
        if target == 19:
            assert (manager.learning.models["room_0"].heating is not None) == observe
    assert orders == [("set_temperature", 19), ("set_temperature", 18)]


@pytest.mark.asyncio
async def test_seed_from_recorder_once(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:1]
    rooms[0].update(rules=[], temperature_sensor="sensor.wall")
    await manager.replace(
        0,
        {
            **manager.config,
            "rooms": rooms,
            OUTDOOR: "sensor.garden",
        },
    )
    await hass.async_block_till_done()
    source = manager.snapshot()["analysis"]["room_0"]["sensor"]
    attrs = dict(hass.states.get(source).attributes)
    climate = rooms[0]["climate"]
    # This cycle crosses two daily query batches.
    base = (dt_util.utcnow() - timedelta(days=1, minutes=20)).timestamp()

    def save(entity, value, minute, attributes=None):
        hass.states.async_set(
            entity,
            value,
            attributes or {},
            force_update=True,
            timestamp=base + minute * MINUTE,
        )

    save("sensor.garden", "4", -2)
    save("sensor.wall", "18", -2)
    for minute, target in ((-1, 20), (0, 20)):
        save(
            climate,
            "heat",
            minute,
            {
                "temperature": target,
                "current_temperature": 18.5,
                "hvac_action": "heating",
            },
        )
        save(
            source,
            "schedule",
            minute + 0.01,
            {**attrs, "target": target, "actual": target, "pending": False},
        )
    for minute, t in ((10, 18.3), (25, 19), (40, 20), (46, 20.2)):
        save("sensor.wall", str(t), minute)
    # A second, 12-minute run with two distinct half-degree readings.
    idle = {"temperature": 20, "hvac_action": "idle"}
    save(climate, "heat", 100, idle)
    save("sensor.wall", "18.5", 101)
    save(climate, "heat", 104, {**idle, "hvac_action": "heating"})
    save("sensor.wall", "19", 110)
    save("sensor.wall", "19.5", 116)
    save(climate, "heat", 116.01, idle)
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    store = learning_store(hass, entry.entry_id)
    await store.async_remove()
    assert await hass.config_entries.async_setup(entry.entry_id)
    observer = entry.runtime_data.learning
    assert observer.replay
    await observer.replay
    stats = observer.summary()["room_0"]
    assert stats["count"] == 2 and stats["speed"] > 0 and stats["heating"]
    assert stats["recent"][-1]["minutes"] == 12
    assert stats["recent"][-1]["speed"] == 5
    assert stats["peaks"] == stats["rests"] == 0
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data.learning.replay is None
    assert entry.runtime_data.learning.summary()["room_0"]["count"] == 2


def probe_sample(model, stamp, air, reported, heating):
    room = {
        "climate": "climate.room",
        "temperature_sensor": "sensor.wall",
        "contacts": [],
    }
    states = {
        "climate.room": State(
            "climate.room",
            "heat",
            {"hvac_action": "heating" if heating else "idle", "temperature": 20},
            last_reported=datetime.fromtimestamp(stamp, UTC),
        ),
        "sensor.wall": State(
            "sensor.wall",
            str(air),
            {"unit_of_measurement": "°C"},
            last_reported=datetime.fromtimestamp(reported, UTC),
        ),
    }
    _observe(
        model,
        room,
        {},
        states.get,
        stamp,
        {"target": 20, "actual": 20, "manual": False, "enabled": True},
        live=True,
    )


def test_old_probe_value_does_not_make_a_five_second_forecast_reliable():
    model = RoomModel()
    for day in range(1, 6):
        start = day * DAY
        probe_sample(model, start, 19.5, start - 30 * MINUTE, True)
        probe_sample(model, start + 5, 20, start + 5, False)
    assert model.predict(Reading(7 * DAY, 19.5, 20, False)) is None


def test_fresh_wall_probe_keeps_real_short_cycles():
    model = RoomModel()
    probe_sample(model, DAY, 18, DAY, True)
    probe_sample(model, DAY + 12 * MINUTE, 19, DAY + 12 * MINUTE, False)
    assert model.summary()["speed"] == 5


@pytest.mark.parametrize("minutes, expected", [(45, 1), (46, 0)])
def test_thermostat_updates_cannot_hide_a_gap_in_wall_probe_reports(minutes, expected):
    model = RoomModel()
    for t in range(0, 46, 5):
        probe_sample(model, DAY + t * MINUTE, 18, DAY, True)
    resumed = DAY + minutes * MINUTE
    probe_sample(model, resumed, 19, resumed, True)
    assert model.summary()["count"] == expected
    if not expected:
        # The next independent 12-minute rise must still be measured.
        probe_sample(model, resumed + 720, 20, resumed + 720, False)
        assert model.summary()["speed"] == 5


def test_stale_wall_probe_restarts_the_window_at_the_fresh_sample():
    model = RoomModel()
    probe_sample(model, DAY, 18, DAY - 30 * MINUTE, True)
    probe_sample(model, DAY + 5, 18.5, DAY + 5, True)
    assert not model.summary()["count"]
    probe_sample(model, DAY + 5 + 12 * MINUTE, 19.5, DAY + 5 + 12 * MINUTE, False)
    assert model.summary()["speed"] == 5


def test_compact_summary_matches_detail_for_each_learning_state():
    model = RoomModel()
    fields = {
        "count",
        "heating_confidence",
        "cooling_confidence",
        "learned",
        "ready",
        "cooling_down",
        "pause_reason",
        "external_gain",
        "slow_heating",
    }
    for day in range(7):
        if day:
            rise(model, day)
        if day == 6:
            model.interrupt("Pilotage manuel")
        full = model.summary()
        assert model.summary(compact=True) == {k: full[k] for k in fields}


def test_heating_stats_follow_live_replacements_and_recorder_replay(monkeypatch):
    model = RoomModel()
    for day in range(5):
        rise(model, day)
    calls = []
    original = thermal.fit

    def track(heating, cooling, peaks, validation, **options):
        calls.append(len(heating))
        return original(heating, cooling, peaks, validation, **options)

    monkeypatch.setattr(thermal, "fit", track)
    assert model.summary(compact=True)["ready"]
    assert model.summary(compact=True)["ready"]
    target = Reading(6 * DAY, 18, 20, True)
    assert model.predict(target) == 45
    assert len(model.summary()["heating"]) == 4
    assert calls == [5]
    model.observe(target)
    model.observe(Reading(6 * DAY + 15 * MINUTE, 18.5, 20, True))
    assert model.summary()["count"] == 6
    model.observe(Reading(6 * DAY + 30 * MINUTE, 19, 20, True))
    assert model.summary()["count"] == 6
    assert calls == [5, 6, 6]
    model.history["heating"] = []
    assert not model.summary(compact=True)["ready"]
    assert model.predict(target) is None


def test_resume_excludes_the_offline_gap_and_stops_at_idle():
    model = RoomModel()
    model.observe(Reading(0, 19, 20, True))
    model.observe(Reading(15 * MINUTE, 19.5, 20, True))
    resumed = RoomModel(json.loads(json.dumps(model.history)))
    resumed.observe(Reading(20 * MINUTE, 19.5, 20, True))
    resumed.observe(Reading(35 * MINUTE, 20, 20, False))
    (row,) = resumed.summary()["recent"]
    assert row["minutes"] == 30
    assert row["rates"] == {"0.5": 2, "1.0": 2}
    assert "durations" not in row
    after_idle = RoomModel(resumed.history)
    after_idle.observe(Reading(36 * MINUTE, 19.5, 20, True))
    after_idle.observe(Reading(51 * MINUTE, 20, 20, False))
    assert after_idle.summary()["count"] == 2


def test_replay_does_not_duplicate_live_cycles():
    past, live = RoomModel(), RoomModel()
    rise(past, 1)
    rise(past, 2)
    rise(live, 2)
    rise(live, 3)
    live.prepend(past, heating_only=False)
    assert [row["started"] for row in live.history["heating"]] == [
        DAY,
        2 * DAY,
        3 * DAY,
    ]


@pytest.mark.parametrize(
    ("air", "slow"), [(19.5, True), (19.6, True), (19.7, False), (20, False)]
)
def test_slow_heat_keeps_its_initial_reference(air, slow):
    model = RoomModel()
    for i in range(5):
        rise(model, i, 45)
    t = 7 * DAY
    model.observe(Reading(t, 19.5, 20, True))
    assert model.check[0] == t + 30 * MINUTE
    model.observe(Reading(t + 15 * MINUTE, air, 20, True))
    model.observe(Reading(t + 31 * MINUTE, air, 20, True))
    assert bool(model.slow_heating) == slow


@pytest.mark.parametrize("restore", [False, True])
def test_one_heat_run_cannot_unlock_preheat_by_restoring_history(restore):
    """Simulate a single continuous 75-minute rise, with optional model reloads."""
    model = RoomModel()
    for i in range(5):
        start = DAY + i * 15 * MINUTE
        model.observe(Reading(start, round(19.5 + i * 0.1, 1), 20, True))
        model.observe(Reading(start + 15 * MINUTE, round(19.6 + i * 0.1, 1), 20, True))
        if restore and i < 4:
            model = RoomModel(deepcopy(model.history))
    summary = model.summary()
    assert summary["count"] == 1 and not summary["ready"]
    assert summary["recent"][0]["minutes"] == 75
    assert summary["speed"] == 0.4
    assert model.predict(Reading(2 * DAY, 19.5, 20, False)) is None


@pytest.mark.asyncio
async def test_transient_recorder_failure_allows_a_retry(climate_server, monkeypatch):
    """An initial Recorder exception should not mark the backfill as complete."""
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    await manager.replace(0, {**manager.config, "rooms": setup_rooms(hass)[:1]})
    await hass.async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await learning_store(hass, entry.entry_id).async_remove()
    original = learning._replay_day
    calls = []

    def fail_once(*args):
        calls.append(args[-2])
        if len(calls) == 1:
            raise RuntimeError("Simulated transient Recorder failure")
        return original(*args)

    monkeypatch.setattr(learning, "_replay_day", fail_once)
    assert await hass.config_entries.async_setup(entry.entry_id)
    observer = entry.runtime_data.learning
    assert observer.replay
    await observer.replay
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert observer.data()["room_0"]["backfill"] == "all"
    rise(observer.models["room_0"], 1)
    assert await hass.config_entries.async_reload(entry.entry_id)
    replay = entry.runtime_data.learning.replay
    if replay:
        await replay
    await hass.async_block_till_done()
    assert len(calls) == learning.HISTORY_DAYS + 1
    assert not entry.runtime_data.learning.backfill
    assert entry.runtime_data.learning.summary()["room_0"]["count"] == 1
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data.learning.replay is None


def old_cycle(start, duration=120):
    return dict(
        started=start,
        time=start + duration * MINUTE,
        gain=0.3,
        minutes=duration,
        speed=0.15,
        rates={"0.5": 0.15},
    )


@pytest.mark.asyncio
async def test_recalculate_heating_from_recorder(climate_server):
    """Upgrade actual Recorder rows, then retry from Analyse without duplicating them."""
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    room = setup_rooms(hass)[0]
    room.update(rules=[])
    room["profiles"]["idle"]["temperature"] = 19
    key, climate = room["id"], room["climate"]
    await manager.replace(0, {**manager.config, "rooms": [room]})
    await hass.async_block_till_done()
    source = manager.snapshot()["analysis"][key]["sensor"]
    base = (dt_util.utcnow() - timedelta(days=2, minutes=50)).timestamp()
    hass.states.async_set(
        source,
        "schedule",
        {"room_id": key, "manual": False, "target": 19, "actual": 19, "pending": False},
        timestamp=base - 2 * MINUTE,
    )
    # One rise straddles a daily boundary. The second run is pure maintenance.
    for offset in (0, 180):
        for minute in (-1, *range(0, 121, 15)):
            hass.states.async_set(
                climate,
                "heat",
                {
                    "temperature": 19,
                    "current_temperature": 18.6
                    if offset == 0 and minute <= 0
                    else 18.9,
                    "hvac_action": "heating" if 0 <= minute < 120 else "idle",
                    "current_humidity": 60 + minute // 15,
                },
                force_update=True,
                timestamp=base + (offset + minute) * MINUTE,
            )
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    expired, missing = old_cycle(base - 8 * DAY), old_cycle(base - DAY)
    original = {
        "heating": [expired, missing, old_cycle(base), old_cycle(base + 180 * MINUTE)],
        "peaks": [{"time": base, "gain": 0.1, "lag": 15}],
        "cooling": [{"time": base, "rate": 0.6, "air": 19, "outdoor": 5}],
    }
    await learning_store(hass, entry.entry_id).async_save(
        {
            key: {
                "identity": [climate, "", []],
                "history": deepcopy(original),
                "backfill": "recalculate",
            }
        }
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    observer = entry.runtime_data.learning
    assert await observer.replay == {
        key: {"recalculated": 1, "maintenance": 1, "cooling_recalculated": 0}
    }
    history = observer.models[key].history
    assert history["previous_heating"] == original["heating"]
    assert history["cooling"] == original["cooling"]
    assert history["peaks"] == original["peaks"]
    assert history["heating"][:-1] == [expired, missing]
    updated = history["heating"][-1]
    assert updated["minutes"] == 15
    assert updated["speed"] == updated["rates"]["0.5"] == 1.2
    assert observer.models[key].predict(Reading(base, 18.7, 19, False)) is None
    assert await hass.config_entries.async_reload(entry.entry_id)
    manager = entry.runtime_data
    assert manager.learning.replay is None
    assert manager.learning.models[key].history == history
    with pytest.raises(ValueError, match="Configuration modifiée"):
        await request(
            hass, "recalculate_learning", room_id=key, revision=manager.revision - 1
        )
    result = await request(
        hass, "recalculate_learning", room_id=key, revision=manager.revision
    )
    assert result == {"recalculated": 1, "maintenance": 0, "cooling_recalculated": 0}
    assert manager.learning.models[key].history == history
    await request(hass, "reset_learning", room_id=key, revision=manager.revision)
    assert not manager.learning.summary()[key]["count"]
    await request(hass, "recalculate_learning", room_id=key, revision=manager.revision)
    assert manager.learning.models[key].history["heating"] == [updated]


def test_recalculate_skips_incomplete_ambiguous_and_live_cycles():
    # A missing start, an early stop, a gap in probe reports, a missing stop.
    current = RoomModel({"heating": [old_cycle(i * DAY) for i in range(1, 5)]})
    live = 5 * DAY
    current.observe(Reading(live, 18.6, 19, True))
    current.observe(Reading(live + 15 * MINUTE, 18.9, 19, True))
    replay = learning._ThermalReplay(current)
    for i in range(1, 6):
        replay.interrupt()
        for t in range(0, 121, 15):
            if (i == 1 and t == 0) or (i == 2 and t > 90):
                continue
            stamp = i * DAY + t * MINUTE
            observed = i * DAY if i == 3 and t < 60 else stamp
            heating = i == 4 or t < (90 if i == 2 else 120)
            replay.observe(Reading(stamp, 18.9, 19, heating, air_time=observed))
    # The live window closes and a new cycle arrives while Recorder is busy.
    current.observe(Reading(live + 30 * MINUTE, 18.9, 19, False))
    rise(current, 6)
    rise(replay, 6)
    before = deepcopy(current.history)
    assert replay.apply(current, 0) == {
        "recalculated": 0,
        "maintenance": 0,
        "cooling_recalculated": 0,
    }
    assert current.history == before


@pytest.mark.asyncio
async def test_recalculate_all_shared_history_and_reset(climate_server, monkeypatch):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:3]
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await hass.async_block_till_done()
    observer = manager.learning
    keys = [r["id"] for r in rooms]
    started, finish = asyncio.Event(), asyncio.Event()
    calls = []

    async def read_day(func, hass, config, specs, models, states, start, end):
        calls.append(set(specs))
        started.set()
        await finish.wait()

    monkeypatch.setattr(
        learning,
        "get_instance",
        lambda _: SimpleNamespace(async_add_executor_job=read_day),
    )
    args = {"revision": manager.revision}
    with pytest.raises(ValueError, match="Configuration modifiée"):
        await request(hass, "recalculate_all_learning", revision=manager.revision - 1)
    task = asyncio.create_task(request(hass, "recalculate_all_learning", **args))
    await asyncio.wait_for(started.wait(), 5)
    try:
        assert all(observer.summary(compact=True)[key]["recalculating"] for key in keys)
        with pytest.raises(ValueError, match="déjà en cours"):
            await request(hass, "recalculate_learning", room_id=keys[0], **args)
        await request(hass, "reset_learning", room_id=keys[2], **args)
        live = observer.models[keys[0]]
        live.observe(Reading(dt_util.utcnow().timestamp(), 18, 20, True))
        heating = live.heating
        assert heating
    finally:
        finish.set()
    result = await task
    assert calls == [set(keys)] * 14
    assert set(result) == set(keys[:2])
    assert live.heating is heating
    assert not observer.models[keys[2]].last_recalculation
    assert not observer.recalculating

    # A single failed room cannot leave a partial update or block the others.
    failed = observer.models[keys[1]]
    before = deepcopy(failed.history)
    apply = learning._ThermalReplay.apply

    def apply_one(self, current, *args, **kwargs):
        if current is failed:
            current.history["peaks"] = [dict(time=1, gain=1, lag=5)]
            raise ValueError("Invalid history")
        return apply(self, current, *args, **kwargs)

    monkeypatch.setattr(learning._ThermalReplay, "apply", apply_one)
    result = await request(hass, "recalculate_all_learning", **args)
    assert set(result) == {keys[0], keys[2]}
    assert failed.history == before
    assert not observer.recalculating


@pytest.mark.asyncio
async def test_heating_replay_interruption_retry_and_concurrent_reset(
    climate_server, monkeypatch
):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    room = setup_rooms(hass)[0]
    key = room["id"]
    await manager.replace(0, {**manager.config, "rooms": [room]})
    await hass.async_block_till_done()
    observer = manager.learning
    base = dt_util.utcnow().timestamp() - DAY
    rows = [old_cycle(base)]
    observer.models[key].history["heating"] = deepcopy(rows)
    observer.backfill[key] = "recalculate"
    started, finish = asyncio.Event(), asyncio.Event()
    fail = True

    async def read_day(func, hass, config, specs, models, states, start, end):
        if not states:
            states[key] = True
            for t in range(0, 121, 15):
                models[key].observe(Reading(base + t * MINUTE, 18.9, 19, t < 120))
        else:
            started.set()
            await finish.wait()
            if fail:
                raise RuntimeError("Recorder failed mid-read")

    monkeypatch.setattr(
        learning,
        "get_instance",
        lambda _: SimpleNamespace(async_add_executor_job=read_day),
    )
    assert await hass.config_entries.async_reload(entry.entry_id)
    observer = entry.runtime_data.learning
    await asyncio.wait_for(started.wait(), 5)
    assert observer.summary()[key]["recalculating"]
    assert observer.models[key].history["heating"] == rows
    # Cancel an automatic run in progress and verify its marker survives a restart.
    started.clear()
    assert await hass.config_entries.async_reload(entry.entry_id)
    observer = entry.runtime_data.learning
    await asyncio.wait_for(started.wait(), 5)
    finish.set()
    await observer.replay
    assert observer.data()[key]["backfill"] == "recalculate"
    assert not observer.summary()[key]["recalculating"]
    assert observer.models[key].history["heating"] == rows
    # A manual query must not monopolize the manager lock or restore a reset room.
    fail = False
    started.clear()
    finish.clear()
    args = {"room_id": key, "revision": entry.runtime_data.revision}
    task = asyncio.create_task(request(hass, "recalculate_learning", **args))
    await asyncio.wait_for(started.wait(), 5)
    with pytest.raises(ValueError, match="déjà en cours"):
        await request(hass, "recalculate_learning", **args)
    await request(hass, "reset_learning", **args)
    finish.set()
    with pytest.raises(ValueError, match="Recalcul interrompu"):
        await task
    assert not observer.summary()[key]["count"]
    assert not observer.backfill


@pytest.mark.asyncio
async def test_unreadable_learning_is_not_overwritten_on_unload(
    climate_server, monkeypatch
):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    room = setup_rooms(hass)[0]
    await manager.replace(0, {**manager.config, "rooms": [room]})
    rise(manager.learning.models[room["id"]], 1)
    assert await hass.config_entries.async_unload(entry.entry_id)
    store = learning_store(hass, entry.entry_id)
    saved = await store.async_load()
    assert saved[room["id"]]["history"]["heating"]

    with monkeypatch.context() as patch:
        original = type(store).async_load

        async def fail_thermal_only(self):
            if self.key == store.key:
                raise OSError("Temporary storage failure")
            return await original(self)

        patch.setattr(type(store), "async_load", fail_thermal_only)
        assert await hass.config_entries.async_setup(entry.entry_id)
        assert entry.runtime_data.learning.replay is None
        assert await hass.config_entries.async_unload(entry.entry_id)
    assert await learning_store(hass, entry.entry_id).async_load() == saved
    assert await hass.config_entries.async_setup(entry.entry_id)


@pytest.mark.asyncio
async def test_upgrade_fits_old_room_from_fourteen_days_once_without_double_counting(
    climate_server,
):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    room = setup_rooms(hass)[0]
    key, valve = room["id"], room["climate"]
    room.update(rules=[], temperature_sensor="sensor.wall")
    await manager.replace(
        0, {**manager.config, "rooms": [room], OUTDOOR: "sensor.garden"}
    )
    await hass.async_block_till_done()
    source = manager.snapshot()["analysis"][key]["sensor"]
    attrs = {
        "room_id": key,
        "manual": False,
        "target": 20,
        "actual": 20,
        "pending": False,
    }
    start = dt_util.utcnow().timestamp() - 12 * DAY

    def save(entity, value, t, attributes=None):
        hass.states.async_set(
            entity, value, attributes or {}, force_update=True, timestamp=t
        )

    for i in range(6):
        base = start + i * DAY
        save("sensor.garden", "5", base - 4 * MINUTE)
        save("sensor.wall", "18", base - 3 * MINUTE)
        save(source, "schedule", base - 2 * MINUTE, attrs)
        save(valve, "heat", base - MINUTE, {"temperature": 20, "hvac_action": "idle"})
        save(valve, "heat", base, {"temperature": 20, "hvac_action": "heating"})
        for t, air in [(15, 18.5), (30, 19), (45, 19.5), (60, 20)]:
            save("sensor.wall", str(air), base + t * MINUTE)
        save(
            valve,
            "heat",
            base + 60 * MINUTE + 1,
            {"temperature": 20, "hvac_action": "idle"},
        )
        for t, air in [(75, 20.15), (91, 20.1), (121, 19.85), (151, 19.6)]:
            save("sensor.wall", str(air), base + t * MINUTE)
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    # One cycle is already present in the 1.4 store, along with an older one
    # outside Recorder. The other five should be added, never counted twice.
    older = old_cycle(start - 4 * DAY)
    existing = old_cycle(start, 60)
    old_attempt = dict(
        due=start + 60 * MINUTE,
        sent=start,
        minutes=60,
        target=20,
        arrival=start + 80 * MINUTE,
        result="reached",
    )
    await learning_store(hass, entry.entry_id).async_save(
        {
            key: {
                "identity": [valve, "sensor.wall", []],
                "history": {"heating": [older, existing]},
                "comfort": [old_attempt],
                "backfill": None,
            }
        }
    )
    assert await hass.config_entries.async_setup(entry.entry_id)
    learner = entry.runtime_data.learning
    assert learner.replay
    await learner.replay
    stats = learner.summary()[key]
    assert stats["count"] == 7 and stats["ready"]
    assert stats["rests"] == stats["peaks"] == 6
    assert stats["model"]["reference"] == 5
    assert stats["model"]["loss"] > 0
    assert stats["recent"][0]["speed"] == 2
    assert stats["preheat"]["error"] == 20
    assert learner.comfort[key].correction(20) == 0
    assert learner.models[key].history["heating"][0] == older
    assert not learner.backfill and not learner.loading
    assert await hass.config_entries.async_reload(entry.entry_id)
    learner = entry.runtime_data.learning
    assert learner.replay is None
    assert learner.summary()[key]["model"] == stats["model"]
    assert learner.summary()[key]["count"] == 7

    # Replay the same six days by hand, with both a hole and a legacy
    # measurement that does not yet have a forecast error.
    history = learner.models[key].history
    cooling = deepcopy(history["cooling"])
    history["cooling"].pop(1)
    del history["cooling"][-1]["forecast_error"]
    del history["cooling"][-1]["forecast_bias"]
    before = deepcopy(history["cooling"])
    args = dict(room_id=key, revision=entry.runtime_data.revision)
    for _ in range(2):
        result = await request(hass, "recalculate_learning", **args)
        assert result["cooling_recalculated"] == 6
        assert history["cooling"] == cooling
        assert history["previous_cooling"] == before
        assert history["heating"][0] == older
    details = learner.summary()[key]["diagnostics"]
    assert details["heating"]["total"] == 7
    assert details["heating"]["usable"] == 6
    assert details["heating"]["with_outdoor"]
    assert details["cooling"]["usable"] == 6
    assert details["cooling"]["checked"] == 1
    assert details["cooling"]["spread"] == 0
    assert details["last_recalculation"]["cooling_found"] == 6
    assert "diagnostics" not in learner.summary(compact=True)[key]
    assert await hass.config_entries.async_reload(entry.entry_id)
    learner = entry.runtime_data.learning
    assert (
        learner.summary()[key]["diagnostics"]["last_recalculation"]
        == details["last_recalculation"]
    )
    assert learner.models[key].history["previous_cooling"] == before
    args["revision"] = entry.runtime_data.revision
    await request(hass, "reset_learning", **args)
    assert learner.summary()[key]["diagnostics"]["last_recalculation"] is None
    assert not learner.models[key].history["cooling"]
    result = await request(hass, "recalculate_learning", **args)
    assert result["cooling_recalculated"] == 6
    assert learner.models[key].history["cooling"] == cooling


def test_recalculate_cooling_preserves_partial_overlapping_and_live_observations():
    def window(day, **kw):
        return {"time": day * DAY, "rate": 0.3, "air": 20, "outdoor": 5, **kw}

    current = RoomModel(
        {"cooling": [window(1), window(2), window(3), window(4, forecast_error=0.1)]}
    )
    replay = learning._ThermalReplay(current)
    live = window(6)
    current.history["cooling"].append(live)
    before = deepcopy(current.history["cooling"])
    replay.history["cooling"] = [
        window(1, rate=0.9),
        window(2, time=2 * DAY + MINUTE),
        window(3, outdoor=None),
        window(4),
        window(5),
        window(6, rate=0.6),
    ]
    # The complete window shifted by one minute can now be matched.
    assert replay.apply(current, DAY - MINUTE)["cooling_recalculated"] == 2
    assert current.history["cooling"] == [
        before[0],
        window(2, time=2 * DAY + MINUTE),
        *before[2:-1],
        window(5),
        live,
    ]
    assert current.history["previous_cooling"] == before
    assert current.last_recalculation["cooling_skipped"] == {
        "boundary": 1,
        "richer": 2,
        "live": 1,
    }


def test_recalculate_cooling_protects_active_interval_and_limits_history():
    current = RoomModel()
    start = (MAX_RECORDS + 2) * DAY
    current.observe(Reading(start, 20, 18, False, 5))
    current.observe(Reading(start + 30 * MINUTE, 20, 18, False, 5))
    replay = learning._ThermalReplay(current)
    # A shift in the recorder timeline must not steal half of the current
    # window, even if the room switches to heating while the query runs.
    row = {"air": 20, "rate": 0.3, "outdoor": 5}
    replay.history["cooling"] = [dict(row, time=start + 60 * MINUTE)]
    current.observe(Reading(start + 45 * MINUTE, 19.9, 21, True, 5))
    assert replay.apply(current, 0)["cooling_recalculated"] == 0
    assert not current.history["cooling"]
    saved = [dict(row, time=n * DAY) for n in range(2, MAX_RECORDS + 2)]
    current.history["cooling"] = saved
    replay = learning._ThermalReplay(current)
    replay.history["cooling"] = [dict(row, time=DAY), dict(row, time=start)]
    assert replay.apply(current, 0)["cooling_recalculated"] == 1
    assert current.history["cooling"] == saved[1:] + [dict(row, time=start)]


def test_recalculation_metadata_ignores_invalid_or_unrelated_fields():
    summary = dict(
        time=10,
        recalculated=2,
        maintenance=1,
        heating_found=4,
        cooling_found=9,
        cooling_recalculated=6,
    )
    assert learning._recalculation_summary(dict(summary, extra="ignored")) == summary
    assert learning._recalculation_summary(dict(summary, time=-1)) is None
    assert learning._recalculation_summary(dict(summary, cooling_found="9")) is None


@pytest.mark.parametrize("shift", [2, 5 * MINUTE])
def test_shifted_hourly_windows_are_replayed_together_once(shift):
    def observe(model, offset):
        for minute in range(0, 751, 15):
            air = 20 - 0.3 * max(0, minute - 30) / 60
            model.observe(Reading(DAY + minute * MINUTE + offset, air, 14, False, 5))

    current = RoomModel()
    observe(current, 0)
    for row in current.history["cooling"]:
        row.pop("forecast_error", None)
    current.interrupt()
    for _ in range(2):
        replay = learning._ThermalReplay(current)
        observe(replay, shift)
        assert replay.apply(current, 0)["cooling_recalculated"] == 12
        assert not current.last_recalculation["cooling_skipped"]
        assert len(current.history["cooling"]) == 12
        assert current.summary()["diagnostics"]["cooling"]["checked"] == 7
        assert len(current.history["cooling_checks"]) == 1
        assert current.history["cooling"][0]["time"] == DAY + 90 * MINUTE + shift


def test_replay_does_not_shift_into_a_retained_neighbour():
    windows = [
        dict(time=DAY + 3600 * i, rate=0.25, air=20, outdoor=5) for i in range(4)
    ]
    current = RoomModel({"cooling": windows})
    replay = learning._ThermalReplay(current)
    replay.history["cooling"] = [
        dict(row, time=row["time"] + 2) for row in windows[:-1]
    ]
    assert replay.apply(current, 0)["cooling_recalculated"] == 0
    assert current.history["cooling"] == windows
    assert current.last_recalculation["cooling_skipped"] == {"overlap": 3}


def test_partial_replay_keeps_heating_forecasts_and_uses_only_earlier_cycles():
    def heat(model, day, shift=0):
        for minute in range(0, 61, 15):
            model.observe(
                Reading(
                    day * DAY + minute * MINUTE + shift,
                    18 + minute / 50,
                    20,
                    minute < 60,
                    5,
                )
            )

    current = RoomModel()
    for day in range(1, 12):
        heat(current, day)
    current.interrupt()
    before = current.summary()["diagnostics"]["heating"]
    assert before["checked"] == 6 and before["error"] == 0
    replay = learning._ThermalReplay(current)
    for day in range(7, 12):
        heat(replay, day, 2)
    assert replay.apply(current, 0)["recalculated"] == 5
    after = current.summary()["diagnostics"]["heating"]
    assert after["checked"] == 6 and after["error"] == 0
    assert after["error_60"]["count"] == 6
    assert len(current.history["heating"]) == 11

    # No warm-up available in this second replay, preserve the richer originals.
    replay = learning._ThermalReplay(current)
    replay.completed.append(
        (7 * DAY + 2, 7 * DAY + 3602, old_cycle(7 * DAY + 2, 60), True)
    )
    assert replay.apply(current, 0)["recalculated"] == 0
    assert current.last_recalculation["heating_skipped"] == {"richer": 1}
    assert current.summary()["diagnostics"]["heating"] == after

    full = learning._ThermalReplay(current)
    for day in range(1, 12):
        heat(full, day)
    assert "forecast_error" not in full.completed[4][2]
    assert full.completed[5][2]["forecast_error"] == 0


def test_replay_enriches_legacy_cooling_without_duplicate_peaks_or_votes():
    peak = dict(time=DAY, gain=0.15, lag=15)
    check = dict(time=DAY - 30 * MINUTE, error_30=0.1, error_60=0.2)
    current = RoomModel({"peaks": [peak], "cooling_checks": [check]})
    for _ in range(2):
        replay = learning._ThermalReplay(current)
        replay.history["peaks"] = [
            dict(peak, heating_minutes=35),
            dict(peak, time=DAY * 2, heating_minutes=10),
        ]
        replay.history["cooling_checks"] = [
            dict(check, phase="after_heat", bias_30=-0.1, error_60=0.3, bias_60=-0.3)
        ]
        replay.history["steady_checks"] = [
            dict(time=DAY, phase="steady", error_30=0.05, bias_30=0.05)
        ]
        replay.apply(current, 0)
        current = RoomModel(current.history)
        assert [p["heating_minutes"] for p in current.history["peaks"]] == [35, 10]
        q = current.summary()["diagnostics"]["cooling"]
        assert q["error_30"]["count"] == 1
        assert q["error_30"]["bias"] == -0.1
        assert q["error_60"] == {"median": 0.2, "count": 1}
        assert q["phases"]["steady"]["error_30"]["count"] == 1
        assert q["phases"]["after_heat"]["error_30"]["count"] == 1


def test_replay_preserves_the_original_verification_of_unchanged_measurements():
    heat = dict(old_cycle(DAY), net_error=0.21)
    cool = dict(time=2 * DAY, air=20, outdoor=5, rate=0.3, forecast_error=0.14)
    current = RoomModel({"heating": [heat], "cooling": [cool]})
    replay = learning._ThermalReplay(current)
    replay.completed.append((DAY, heat["time"], dict(heat, net_error=0.05), True))
    replay.history["cooling"] = [dict(cool, forecast_error=0.07)]
    replay.apply(current, 0)
    assert current.history["heating"] == [heat]
    assert current.history["cooling"] == [cool]
    replay = learning._ThermalReplay(current)
    replay.completed.append((DAY, heat["time"], None, True))
    assert replay.apply(current, 0)["maintenance"] == 0
    assert current.history["heating"] == [heat]


@pytest.mark.parametrize("shift", [-5 * MINUTE, 2])
def test_shifted_neighbours_free_a_missing_interval_on_first_replay(shift):
    saved = [dict(time=DAY + i * 3600, rate=0.25, air=20, outdoor=5) for i in range(3)]
    current = RoomModel({"cooling": [saved[0], saved[2]]})
    recovered = [dict(row, time=row["time"] + shift) for row in saved]
    for _ in range(2):
        replay = learning._ThermalReplay(current)
        replay.history["cooling"] = recovered.copy()
        assert replay.apply(current, 0)["cooling_recalculated"] == 3
        assert current.history["cooling"] == recovered
        assert not current.last_recalculation["cooling_skipped"]
