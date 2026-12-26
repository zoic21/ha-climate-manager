"""Thermal learning against timed observations, real HA events and Recorder."""

import json
from datetime import timedelta

import pytest
from benchmark_conditions import setup_rooms
from homeassistant.components.recorder import get_instance
from homeassistant.core import State
from homeassistant.util import dt as dt_util
from test_integration import request

from custom_components.climate_manager.config_yaml import _parse, export_yaml
from custom_components.climate_manager.const import OUTDOOR, WATER
from custom_components.climate_manager.controller import MODE_WAIT
from custom_components.climate_manager.engine import CONTACT_WAIT
from custom_components.climate_manager.learning import (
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


def rise(
    model,
    day,
    duration=40,
    outdoor=4,
    water=39,
    valve=18.5,
    *,
    heating=None,
    others=None,
):
    stamp = day * DAY

    def point(minute, air, target=20):
        model.observe(
            Reading(
                stamp + minute * MINUTE,
                air,
                target,
                heating,
                valve,
                outdoor,
                water,
                others,
            )
        )

    point(-1, 18, 18)
    point(0, 18)
    prediction = model.summary()["current"]
    point(10, 18.1)
    point(15, 18.4)
    point(duration, 20)
    point(duration + 5, 20.1)
    return prediction


def test_time_weighted_heat_excludes_idle_missing_and_confirmation():
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 18, False))
    for minute, air, heating, water, others in (
        (0, 18, True, 30, 1),
        (2, 19, True, 50, 3),
        (3, 19, True, 50, 3),  # Repeated reports must not weight this interval twice.
        (10, 19, False, 95, 7),
        (13, 19, True, None, 0),
        (15, 19.5, True, 40, 2),
        (20, 20, True, 90, 8),
        (25, 20.1, True, 90, 8),
    ):
        model.observe(
            Reading(minute * MINUTE, air, 20, heating, water=water, others=others)
        )
    row = model.history["cycles"][0]
    assert row["minutes"] == 20 and row["heating_minutes"] == 17
    assert row["water_minutes"] == 15
    assert row["water_mean"] == 44 and "water_max" not in row
    assert row["water_delta"] == 24.97  # (2×12 + 8×31 + 5×20.5) / 15
    assert row["others_mean"] == 2.12 and "others_max" not in row
    assert row["delta_15"] == 27.2 and row["others_15"] == 2.17
    assert RoomModel(model.history).summary()["recent"] == [row]


def test_review_compares_only_the_first_fifteen_minutes_and_keeps_initial_error():
    model = RoomModel()

    def cycle(day, flow, others, duration, later):
        def point(minute, air, water, active, target=20):
            model.observe(
                Reading(
                    day * DAY + minute * MINUTE,
                    air,
                    target,
                    True,
                    water=water,
                    others=active,
                )
            )

        point(-1, 18, 25, 0, target=18)
        point(0, 18, 25, 0)
        point(1, 18, flow, others)
        assert model.summary()["revised"] is None
        point(16, 18.5, later, 0)  # Interval straddles the checkpoint.
        live = model.summary()
        point(duration, 20, 25, 0)
        point(duration + 5, 20, 25, 0)
        return live

    for i in range(5):
        cycle(3 * i, 35, 1, 50, 70)
        cycle(3 * i + 1, 55, 1, 30, 25)
        cycle(3 * i + 2, 55, 4, 45, 70)
    live = cycle(15, 55, 1, 32, 75)
    assert live["current"]["minutes"] == 45
    assert live["revised"]["minutes"] == 30 and live["revised"]["matches"] == 5
    row = model.history["cycles"][-1]
    assert row["delta_15"] == 35 and row["gain_15"] == 0.467
    assert row["estimate"] == 45 and row["revised_estimate"] == 30
    stats = model.summary()
    assert stats["paired"] == 1
    assert stats["paired_error"] == 13 and stats["revised_error"] == 2
    assert RoomModel(model.history).summary() == stats


def test_old_cycles_and_unknown_activity_keep_their_own_baselines():
    model = RoomModel()
    for day in range(5):
        rise(model, day)
    row = model.history["cycles"][-1]
    assert row["heating_minutes"] is None and row["water_mean"] == 39
    assert row["others_mean"] is None and row["reported_15"] == 0
    rise(model, 5, heating=True)
    assert model.history["cycles"][-1]["revised_estimate"] is None
    old = {
        k: row[k] for k in ("time", "gap", "valve_gap", "outdoor", "water", "minutes")
    }
    restored = RoomModel({"cycles": [old]})
    assert restored.summary()["count"] == 1
    rise(restored, 7, water=None, others=0)
    row = restored.history["cycles"][-1]
    assert row["water_mean"] is row["water_delta"] is None
    assert row["others_mean"] == 0
    assert row["delta_15"] is None and row["gain_15"] == 0.4


@pytest.mark.parametrize(
    ("lost_at", "reported_at", "revised"),
    [(9, 15, False), (10, 15, True), (10, 22, False)],
)
def test_review_requires_coverage_and_never_appears_late(lost_at, reported_at, revised):
    model = RoomModel()
    for day in range(5):
        rise(model, day, heating=True)
    start = 6 * DAY
    for minute, water, target in (
        (-1, 39, 18),
        (0, 39, 20),
        (lost_at, None, 20),
        (reported_at, 39, 20),
    ):
        model.observe(
            Reading(start + minute * MINUTE, 18, target, True, 18.5, 4, water)
        )
    assert model.summary()["current"]["minutes"] == 40
    assert (model.summary()["revised"] is not None) == revised


def test_live_speed_is_provisional_and_includes_pauses():
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18.3, 18, False))
    model.observe(Reading(0, 18.3, 22, True))
    model.observe(Reading(10 * MINUTE, 18.8, 22, False))
    model.observe(Reading(15 * MINUTE - 1, 18.8, 22, False))
    assert "speed" not in model.summary()["live_heat"]
    model.observe(Reading(15 * MINUTE, 18.8, 22, True))
    assert model.summary()["live_heat"]["speed"] == 2
    model.observe(Reading(25 * MINUTE, 18.79, 22, True))
    assert "gain" not in model.summary()["live_heat"]
    model.observe(Reading(70 * MINUTE, 20.5, 22, True))
    stats = model.summary()
    live = stats["live_heat"]
    assert live["gain"] == 2.2 and live["speed"] == 1.89
    assert live["elapsed_minutes"] == 70 and live["heating_minutes"] == 65
    assert stats["speed"] is None and not stats["recent"] and stats["needed"] == 5
    assert not any(model.history.values())
    model.observe(Reading(70 * MINUTE, 20.5, 18, False))
    assert model.summary()["live_heat"] is None
    assert model.summary()["speed"] == 1.89 and model.summary()["partials"] == 1


@pytest.mark.parametrize("drop", [False, True])
def test_timeout_keeps_speed_once_and_is_still_a_missed_target(drop):
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 18, False))
    for minute in range(0, 240, 30):
        model.observe(Reading(minute * MINUTE, 18 + minute / 80, 22, True))
    model.observe(Reading(240 * MINUTE, 21, 18 if drop else 22, False))
    model.observe(Reading(245 * MINUTE, 21.3, 18, False))
    stats = model.summary()
    assert stats["speed"] == 0.75 and stats["live_heat"] is None
    assert stats["count"] == len(stats["recent"]) == 1
    assert stats["reached"] == stats["partials"] == stats["tested"] == 0
    assert stats["needed"] == 4 and stats["minutes"] is None
    assert stats["recent"][0]["levels"]["20.5"] == 200
    assert "21.0" not in stats["recent"][0]["levels"]
    assert stats["recent"][0]["final_air"] == 21
    assert RoomModel(model.history).summary() == stats


@pytest.mark.parametrize(
    ("active", "air", "speed"),
    [(None, 21, None), (False, 21, None), (True, 18.49, None), (True, 21, 0.75)],
)
def test_timeout_uses_only_readings_up_to_four_hours(active, air, speed):
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 18, False))
    for minute in range(0, 240, 25):
        model.observe(Reading(minute * MINUTE, air if minute else 18, 22, active))
    model.observe(Reading(250 * MINUTE, 22.5, 22, True))
    row = model.history["cycles"][0]
    assert row["final_air"] == air and row["minutes"] is None
    assert row["speed"] == speed
    assert bool(row["levels"]) == (speed is not None)


@pytest.mark.parametrize("held", [True, False])
def test_confirmation_can_finish_after_four_hours(held):
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 18, False))
    for minute in range(0, 240, 30):
        model.observe(Reading(minute * MINUTE, 18, 22, True))
    model.observe(Reading(240 * MINUTE, 22, 22, False))
    model.observe(Reading(242 * MINUTE, 22.4, 22, False))
    assert model.summary()["live_heat"]["gain"] == 4
    assert not model.history["cycles"]
    model.observe(Reading(245 * MINUTE, 22 if held else 21.9, 22, False))
    stats = model.summary()
    assert stats["reached"] == int(held)
    assert stats["minutes"] == (240 if held else None)
    assert stats["speed"] == 1 and stats["count"] == 1
    assert stats["recent"][0]["levels"]["20.0"] == 225
    assert "22.0" not in stats["recent"][0]["levels"]


def test_false_arrival_and_timeout_do_not_distort_water_stats():
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 18, True))
    for minute, air, water in (
        (0, 18, 30),
        (10, 20, 50),
        (12, 19.8, 50),
        (20, 20, 90),
        (25, 20, 90),
    ):
        model.observe(Reading(minute * MINUTE, air, 20, True, water=water))
    assert model.history["cycles"][0]["water_mean"] == 40
    model.observe(Reading(DAY - MINUTE, 18, 18, True))
    for minute in range(0, 251, 25):
        model.observe(Reading(DAY + minute * MINUTE, 18, 20, True, water=35))
    row = model.history["cycles"][-1]
    assert row["minutes"] is None
    assert row["water_minutes"] == row["heating_minutes"] == 240


def test_forecast_uses_only_previous_comparable_cycles():
    model = RoomModel()
    for i, duration in enumerate((38, 39, 40, 41, 42)):
        assert rise(model, i, duration) is None
    assert rise(model, 5, 24, outdoor=16) is None
    assert rise(model, 6, 25, water=60) is None
    assert rise(model, 7, 26, valve=20) is None
    prediction = rise(model, 8, 48)
    assert prediction == {
        "matches": 5,
        "minutes": 40,
        "baseline": 38.5,
        "confidence": "medium",
        "spread": 1,
    }
    stats = model.summary()
    assert stats["count"] == stats["reached"] == 9
    assert stats["delay"] == 10 and stats["tested"] == 1
    assert stats["error"] == 8 and stats["baseline_error"] == 9.5
    assert stats["cooling"] is None and not stats["peaks"]
    assert stats["recent"][-1]["speed"] == 2.5
    assert rise(model, 9, outdoor=None, water=None) is not None
    assert RoomModel(model.history).summary() == model.summary()


def test_inclusive_matching_limits_and_past_only_baseline():
    model = RoomModel()
    # 1.1 - 0.6 is slightly larger than 0.5 in binary floating point.
    for day, duration in enumerate((20, 25, 30, 40, 45, 50, 55)):
        stamp = day * DAY
        for minute, air, target in (
            (-1, 19.4, 19),
            (0, 19.4, 20),
            (15, 19.6, 20),
            (duration, 20, 20),
            (duration + 5, 20, 20),
        ):
            model.observe(
                Reading(stamp + minute * MINUTE, air, target, None, 19, 3, 35)
            )
    # A clock correction or replay must not leak the seventh cycle into either estimate.
    replay = RoomModel(model.history)
    replay.observe(Reading(6 * DAY - MINUTE, 18.9, 18, None))
    replay.observe(Reading(6 * DAY, 18.9, 20, None, 18.25, 8, 45))
    assert replay.summary()["current"] == {
        "matches": 6,
        "minutes": 40,
        "baseline": 35,
        "confidence": "medium",
        "spread": 10,
    }


def test_durations_rates_and_dispersion_are_in_minutes_and_degrees_per_hour():
    model = RoomModel()
    for day, duration in enumerate((20, 30, 40, 60)):
        rise(model, day, duration)
    stats = model.summary()
    assert stats["minutes"] == 35 and stats["spread"] == 10
    # Median of the four individual rates (6, 4, 3, 2), including reaction time.
    assert stats["speed"] == 3.5 and stats["delay"] == 10


def test_first_idle_observation_starts_settling_and_uses_actual_duration():
    model = RoomModel()
    for minute, air in ((0, 20), (30, 19.8), (65, 19.5), (105, 19.05)):
        model.observe(Reading(minute * MINUTE, air, 19, False, outdoor=-0.2))
    stats = model.summary()
    # A drop of 0.75 °C in 75 minutes after the 30-minute settling period.
    assert stats["cooling"] == 0.6 and stats["rests"] == 1
    assert stats["cooling_now"] is None and stats["cooling"] == 0.6
    assert stats["peaks"] == 0


def test_lower_target_at_stop_does_not_create_overshoot():
    model = RoomModel()
    model.observe(Reading(0, 20, 20, True))
    for minute, air in ((1, 20), (11, 20.2), (31, 20)):
        model.observe(Reading(minute * MINUTE, air, 17, False))
    stats = model.summary()
    assert stats["overshoot"] is None
    assert stats["peaks"] == 1 and stats["gain"] == 0.2 and stats["lag"] == 10


@pytest.mark.parametrize(
    ("hold", "learn"),
    [
        ({"error": MODE_WAIT, "fault": False}, True),
        ({"error": MODE_WAIT, "fault": False, "manual": True}, False),
        ({"error": CONTACT_WAIT, "fault": False, "contact": "A"}, False),
        ({"error": "Échec de transmission", "fault": True}, False),
    ],
)
def test_night_to_present_waits_for_confirmed_rise(hold, learn):
    model = RoomModel()
    room = {"id": "bed", "climate": "climate.bed", "contacts": []}
    start = dt_util.utcnow()

    def sample(seconds, air, target, actual, **status):
        stamp = start + timedelta(seconds=seconds)
        state = State(
            room["climate"],
            "heat",
            {"current_temperature": air, "temperature": actual},
            last_updated=stamp,
        )
        decision = {"manual": False, "target": target, "actual": actual, **status}
        _observe(
            model, room, {"rooms": [room]}, lambda _: state, stamp.timestamp(), decision
        )

    sample(-1, 19.5, 19.5, 19.5)
    sample(0, 19.5, 20.5, 19.5, **hold)
    sample(60, 19.5, 20.5, 19.5, pending=True)
    assert model.rise is None
    sample(70, 19.5, 20.5, 20.5)
    assert (model.rise is not None) == learn
    sample(70 + 30 * MINUTE, 20.5, 20.5, 20.5)
    sample(70 + 35 * MINUTE, 20.5, 20.5, 20.5)
    assert model.summary()["speed"] == (2 if learn else None)


@pytest.mark.parametrize("valve_first", [False, True])
def test_bathroom_slot_ends_before_target(valve_first):
    model = RoomModel()
    room = {"id": "bath", "climate": "climate.bath", "contacts": []}
    config = {"rooms": [room]}
    start = dt_util.utcnow()

    def sample(minute, air, target, actual, action="heating"):
        stamp = start + timedelta(minutes=minute)
        state = State(
            room["climate"],
            "heat",
            {"current_temperature": air, "temperature": actual, "hvac_action": action},
            last_updated=stamp,
        )
        decision = {
            "manual": False,
            "target": target,
            "actual": actual,
            "pending": target < actual,
        }
        return _observe(
            model, room, config, lambda _: state, stamp.timestamp(), decision
        )

    sample(-1, 18.2, 17, 17, "idle")
    assert model.previous.valve is None and model.previous.air == 18.2
    for minute, air in ((0, 18.2), (40, 19.8), (80, 21), (105, 21.6)):
        sample(minute, air, 22, 22)
    target, actual = (22, 18) if valve_first else (18, 22)
    assert not sample(107, 21.7, target, actual)
    assert not model.summary()["partials"]
    assert sample(108, 21.8, 18, 18)
    sample(109, 21.8, 18, 18, "idle")
    sample(119, 22.1, 18, 18, "idle")
    assert sample(139, 22, 18, 18, "idle")
    stats = model.summary()
    assert stats["partials"] == 1 and stats["speed"] == 1.96
    assert stats["recent"][0]["heating_minutes"] == 107
    assert stats["count"] == stats["reached"] == stats["tested"] == 0
    assert stats["needed"] == 4 and stats["minutes"] is None
    assert stats["recent"][0]["levels"]["21.0"] == 80
    assert "21.5" not in stats["recent"][0]["levels"]
    assert stats["gain"] == 0.3 and stats["overshoot"] is None
    assert RoomModel(model.history).summary() == stats


@pytest.mark.parametrize(
    ("heating", "minutes", "air", "accepted"),
    [(True, 10, 18.5, 1), (True, 9, 19, 0), (True, 21, 18.49, 0), (None, 25, 19, 0)],
)
def test_partial_requires_effective_heat_and_measured_gain(
    heating, minutes, air, accepted
):
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 17, False))
    model.observe(Reading(0, 18, 22, heating))
    model.observe(Reading(minutes * MINUTE, air, 22, False))
    model.observe(Reading(30 * MINUTE, air, 18, False))
    assert model.summary()["partials"] == accepted
    if accepted:
        assert model.summary()["speed"] == 1
    model.observe(Reading(35 * MINUTE, air + 0.2, 18, False))
    model.observe(Reading(55 * MINUTE, air, 18, False))
    assert model.summary()["peaks"] == int(bool(heating))


@pytest.mark.parametrize(
    ("active", "elapsed", "reason"),
    [
        (10 * MINUTE, 15 * MINUTE, None),
        (10 * MINUTE - 1, 15 * MINUTE, "insufficient_heat"),
        (10 * MINUTE, 15 * MINUTE - 1, "short_cycle"),
    ],
)
def test_partial_thresholds_at_first_sign_of_setpoint_drop(active, elapsed, reason):
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 17, False))
    model.observe(Reading(0, 18, 20, True))
    model.observe(Reading(active, 18.3, 20, False))
    model.observe(Reading(elapsed, 18.5, 20, False))
    assert ("speed" in model.summary()["live_heat"]) == (reason is None)
    model.pending_drop(Reading(elapsed, 18.5, 17, False))
    model.observe(Reading(elapsed + MINUTE, 18.6, 17, False))
    stats = model.summary()
    if reason:
        assert stats["last_skipped"] == {"time": 0, "reason": reason}
        assert stats["partials"] == 0 and stats["speed"] is None
    else:
        assert stats["partials"] == 1 and stats["speed"] == 2
        assert stats["recent"][0]["heating_minutes"] == 10


def test_office_keeps_rising_after_valve_stops():
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18.7, 18.5, False))
    model.observe(Reading(0, 18.7, 20.5, True))
    model.observe(Reading(12 * MINUTE, 19.5, 20.5, False))
    model.observe(Reading(21 * MINUTE, 20.5, 20.5, False))
    # The target was reached, but the setpoint drops before confirmation.
    model.observe(Reading(24 * MINUTE, 20.7, 18.5, False))
    stats = model.summary()
    assert stats["partials"] == 1 and stats["speed"] == 5
    assert stats["recent"][0]["heating_minutes"] == 12
    assert stats["reached"] == 0 and stats["needed"] == 4
    assert stats["recent"][0]["levels"]["19.5"] == 12
    assert "20.5" not in stats["recent"][0]["levels"]
    assert stats["last_skipped"] is None


def test_last_skipped_rise_is_separate_from_measurements():
    model = RoomModel()
    model.observe(Reading(0, 19.8, 18, False))
    model.observe(Reading(60, 19.8, 20, True))
    assert model.summary()["last_skipped"] == {"time": 60, "reason": "small_gap"}
    model.observe(Reading(120, 19.9, 20, True))
    assert not model.summary()["count"] and not model.summary()["recent"]
    model.observe(Reading(180, 20.2, 20.5, True))
    assert model.rise  # Exactly 0.3 °C qualifies.
    model.observe(Reading(480, 20.3, 18, False))
    assert model.last_skipped == {"time": 180, "reason": "low_gain"}
    model.observe(Reading(540, 20, 22, True))
    model.observe(Reading(900, 20.7, 18, False))
    assert model.last_skipped == {"time": 540, "reason": "short_cycle"}
    assert not model.summary()["partials"] and model.summary()["needed"] == 5
    restored = RoomModel(model.history, model.last_skipped)
    assert restored.summary()["last_skipped"] == model.last_skipped
    assert RoomModel(model.history, {"time": "bad"}).last_skipped is None


def test_partials_do_not_reduce_forecast_confidence():
    model = RoomModel()
    for day in range(5):
        rise(model, day)
    for day in range(5, 7):
        start = day * DAY
        model.observe(Reading(start - MINUTE, 18, 17, False))
        model.observe(Reading(start, 18, 20, True))
        model.observe(Reading(start + 30 * MINUTE, 19, 17, False))
    assert model.summary()["partials"] == 2
    assert model.predict(Reading(10 * DAY, 18, 20, False)) == 40


def test_partial_levels_predict_the_requested_temperature_once_per_cycle():
    model = RoomModel()

    def point(day, minute, air, target=22, **conditions):
        context = dict(valve=18.6, outdoor=4, water=50, others=1)
        context.update(conditions)
        return Reading(day * DAY + minute * MINUTE, air, target, True, **context)

    for day in range(5):
        for minute, air in (
            (-1, 18.3),
            (0, 18.3),
            (15, 19),
            (25, 19.5),
            (40, 20),
            (70, 20.5),
        ):
            model.observe(point(day, minute, air, 18 if minute == -1 else 22))
        assert model.predict(point(6, 0, 18.3, 20)) is None
        assert model.summary()["live_heat"]["levels"] == {
            "19.0": 15,
            "19.5": 25,
            "20.0": 40,
        }
        model.observe(point(day, 75, 20.5, 18))
        assert model.summary()["usable"] == day + 1
        assert model.summary()["needed"] == 4 - day
    model = RoomModel(json.loads(json.dumps(model.history)))
    assert model.summary()["reached"] == model.summary()["count"] == 0
    for target, minutes in (
        (19, 15),
        (19.5, 25),
        (20, 40),
        (20.5, 70),
        (21, None),
        (22, None),
    ):
        assert model.predict(point(6, 0, 18.3, target)) == minutes
    for change in (dict(water=61), dict(outdoor=-2), dict(valve=19.4)):
        assert model.predict(point(6, 0, 18.3, 20, **change)) is None
    assert model.predict(point(6, 0, 18.9, 20)) is None
    assert model.predict(point(4, 0, 18.3, 20)) is None

    model.observe(point(6, -1, 18.3, 18))
    model.observe(point(6, 0, 18.3, 20))
    model.observe(point(6, 15, 19, 20))
    expected = {
        "matches": 5,
        "minutes": 40,
        "baseline": 40,
        "confidence": "medium",
        "spread": 0,
    }
    assert model.summary()["current"] == model.summary()["revised"] == expected
    model.observe(point(6, 43, 20, 20))
    model.observe(point(6, 48, 20, 20))
    stats = model.summary()
    assert stats["tested"] == stats["reached"] == 1
    assert stats["error"] == stats["revised_error"] == 3


def test_levels_interpolate_jumps_reject_spikes_and_keep_first_stable_crossing():
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 18, False))
    for minute, air in (
        (0, 18),
        (10, 19),
        (14, 18.8),
        (15, 18.8),
        (22, 19.5),
        (27, 19.5),
        (30, 18.8),
        (40, 20.5),
        (45, 20.5),
    ):
        model.observe(Reading(minute * MINUTE, air, 21, True))
    # 19 °C first held from the second crossing. The later dip does not
    # replace it or the two other confirmed levels with a second sample.
    levels = model.summary()["live_heat"]["levels"]
    assert levels == pytest.approx(
        {
            "18.5": 5,
            "19.0": 17,
            "19.5": 22,
            "20.0": 30 + 10 * 1.2 / 1.7,
            "20.5": 40,
        }
    )
    model.observe(Reading(50 * MINUTE, 21, 21, True))
    model.observe(Reading(55 * MINUTE, 21.1, 21, False))
    row = model.history["cycles"][0]
    assert row["levels"] == levels and row["minutes"] == 50
    assert model.summary()["usable"] == 1


def test_mix_of_real_targets_and_levels_keeps_the_success_ratio_per_target():
    model = RoomModel()
    for day in range(5):
        start = day * DAY
        target = 20 if day < 2 else 20.5
        model.observe(Reading(start - MINUTE, 18, 18, False))
        for minute, air in ((0, 18), (20, 20), (25, 20), (40, 20.5), (45, 20.5)):
            model.observe(Reading(start + minute * MINUTE, air, target, True))
    # With a half-degree tolerance a complete cycle could match twice.
    model.observe(Reading(5 * DAY - MINUTE, 18, 18, False))
    model.observe(Reading(5 * DAY, 18, 20, True))
    assert model.summary()["current"] == {
        "matches": 5,
        "minutes": 20,
        "baseline": 20,
        "confidence": "medium",
        "spread": 0,
    }
    # Only three cycles reached 20.5, even though 20 is within the old tolerance.
    assert model.predict(Reading(6 * DAY, 18, 20.5, False)) is None
    for day in (6, 7):
        start = day * DAY
        model.observe(Reading(start - MINUTE, 18, 18, False))
        for minute in range(0, 241, 30):
            model.observe(
                Reading(start + minute * MINUTE, 19 if minute else 18, 22, True)
            )
        # A miss at 20 °C counts against that forecast even if 19 °C was useful.
        assert model.predict(Reading(8 * DAY, 18, 20, False)) == (
            20 if day == 6 else None
        )
    assert model.predict(Reading(8 * DAY, 18, 19, False)) == 10
    assert model.predict(Reading(8 * DAY, 18, 22, False)) is None


def test_missing_or_invalid_levels_cannot_train_lower_targets():
    model = RoomModel()
    for day in range(5):
        rise(model, day)
    history = model.history
    for row in history["cycles"]:
        del row["levels"]  # Stored before intermediate times were available.
    restored = RoomModel(history)
    assert restored.predict(Reading(6 * DAY, 18, 20, True)) == 40
    assert restored.predict(Reading(6 * DAY, 18, 19.5, True)) is None
    for levels in (None, [], {"x": 10}, {"19.5": -2}, {"19.5": float("nan")}):
        history["cycles"][0]["levels"] = levels
        assert RoomModel(history).summary()["count"] == 4


@pytest.mark.parametrize("reason", ["manual", "contact", "error", "gap", "cancel"])
def test_interrupted_drop_discards_the_partial_and_stop(reason):
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 17, False))
    model.observe(Reading(0, 18, 20, True))
    model.pending_drop(Reading(25 * MINUTE, 19, 17, True))
    if reason in ("manual", "contact", "error"):
        decision = {"manual": False, reason: True, "actual": 17, "target": 17}
        _observe(
            model,
            {"climate": "climate.bath", "contacts": []},
            {},
            lambda entity: State(
                entity,
                "heat",
                {"temperature": 17, "current_temperature": 19, "hvac_action": "idle"},
            ),
            26 * MINUTE,
            decision,
        )
    target = 20 if reason == "cancel" else 17
    end = 46 if reason == "gap" else 27
    for minute in (end, end + 10, end + 30):
        model.observe(Reading(minute * MINUTE, 19, target, False))
    assert not model.summary()["partials"] and not model.summary()["peaks"]
    expected = {
        "manual": "manual",
        "contact": "opening",
        "error": "fault",
        "gap": "gap",
        "cancel": "setpoint",
    }
    assert model.last_skipped == {"time": 0, "reason": expected[reason]}


def test_restart_before_a_peak_can_be_measured_is_not_a_zero_gain():
    model = RoomModel()
    model.observe(Reading(0, 19, 20, True))
    model.observe(Reading(10 * MINUTE, 19.5, 20, False))
    model.observe(Reading(22 * MINUTE, 19.8, 20, True))
    assert model.summary()["peaks"] == 0


def test_hold_gaps_and_unreached_target():
    model = RoomModel()

    def point(minute, air=18, target=20):
        model.observe(Reading(minute * 60, air, target, None))

    point(-1, target=18)
    model.interrupt(awaiting_confirmation=True)
    point(0)
    point(10, 20)
    point(11, 19.9)
    point(18, 20)
    assert not model.summary()["count"]
    point(23, 20)
    assert model.summary()["minutes"] == 18
    point(25, target=18)
    point(26)
    point(80, 20)  # Gap, not a delayed success.
    point(85, 20)
    point(90, target=18)
    point(99)
    model.interrupt()
    point(110, 20)
    point(120, 20)
    assert model.summary()["count"] == 1
    point(121, target=18)
    point(122)
    for n in range(1, 9):
        point(122 + 30 * n, 18.1)
    assert model.summary()["count"] == 2 and model.summary()["reached"] == 1
    assert model.history["cycles"][-1]["minutes"] is None


def test_history_is_bounded_and_failures_reduce_confidence():
    model = RoomModel()
    for day in range(MAX_RECORDS + 2):
        rise(model, day)
    assert model.summary()["count"] == MAX_RECORDS
    assert model.history["cycles"][0]["started"] == 2 * DAY
    for day in range(MAX_RECORDS + 2, MAX_RECORDS + 7):
        start = day * DAY
        model.observe(Reading(start - MINUTE, 18, 18, None))
        for minute in range(0, 241, 30):
            model.observe(Reading(start + minute * MINUTE, 18, 20, None, 18.5, 4, 39))
    assert model.history["cycles"][-1]["estimate"] == 40
    assert model.history["cycles"][-1]["error"] is None
    assert rise(model, MAX_RECORDS + 7) is None


def test_inertia_cooling_and_unknown_activity():
    model = RoomModel()
    for minute, air, heating in (
        (0, 19, True),
        (15, 19.9, False),
        (30, 20.3, False),
        (45, 20.2, False),
        (75, 20.0, False),
        (105, 19.7, False),
        (115, 19.5, None),
        (145, 19.3, False),
        (175, 19.1, False),
        (195, 19, True),
    ):
        model.observe(Reading(minute * MINUTE, air, 20, heating, outdoor=2))
    stats = model.summary()
    assert stats["gain"] == 0.4 and stats["lag"] == 15
    assert stats["overshoot"] == 0.3 and stats["peaks"] == 1
    assert stats["cooling"] == 0.5 and stats["rests"] == 1
    assert stats["cooling_now"] is None and stats["cooling"] == 0.5


def test_global_sensors_are_optional_and_portable():
    old = {"mode_entity": "", "return_entity": "", "rooms": []}
    for config in (
        old,
        {**old, OUTDOOR: "sensor.garden"},
        {**old, OUTDOOR: "sensor.garden", WATER: "sensor.flow"},
    ):
        assert _parse(export_yaml(config)) == config
    for invalid in (
        {OUTDOOR: "climate.home"},
        {WATER: None},
        {OUTDOOR: "sensor.t", WATER: "sensor.t"},
    ):
        with pytest.raises(ValueError):
            validate({**old, **invalid})
    assert _degrees("41", "°F") == 5 and _degrees("312.15", "K") == 39
    for value, unit in (("bad", "°C"), ("inf", None), ("nan", None), ("50", "%")):
        assert _degrees(value, unit) is None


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
    hass.states.async_set("sensor.flow", "37.3")
    orders = []

    async def record(call):
        orders.append(dict(call.data))

    hass.services.async_register("climate", "set_temperature", record)
    config = {
        **manager.config,
        "rooms": rooms,
        OUTDOOR: "sensor.garden",
        WATER: "sensor.flow",
    }
    await manager.replace(0, config)
    await hass.async_block_till_done()
    model = manager.learning.models[key]
    assert model.previous.air == 18 and model.previous.valve == 18.7
    assert model.previous.outdoor == 5 and model.previous.water == 37.3
    ctrl = manager.ctrl
    await manager.replace(manager.revision, {**config, WATER: ""})
    await hass.async_block_till_done()
    assert manager.ctrl is ctrl and model.previous.water is None
    await manager.replace(manager.revision, config)
    await hass.async_block_till_done()
    assert manager.ctrl is ctrl and model.previous.water == 37.3
    assert not orders
    await manager.set_temperature(key, "idle", 20)
    await hass.async_block_till_done()
    assert model.rise is None
    assert len(orders) == 1 and orders[0]["temperature"] == 20
    assert ctrl.status[key]["pending"]
    await manager.replace(manager.revision, {**manager.config, WATER: "sensor.supply"})
    await hass.async_block_till_done()
    assert manager.ctrl is ctrl and ctrl.status[key]["pending"] and len(orders) == 1
    attrs.update(temperature=20, hvac_action="heating")
    hass.states.async_set(thermostat, "heat", attrs)
    await hass.async_block_till_done()
    assert model.rise and model.rise.start.target == 20
    assert model.rise.start.others == 1
    hass.states.async_set("sensor.supply", "47.5")
    await hass.async_block_till_done()
    assert model.previous.water == 47.5
    hass.states.async_set(
        other, "heat", {**hass.states.get(other).attributes, "hvac_action": "idle"}
    )
    await hass.async_block_till_done()
    assert model.previous.others == 0
    hass.states.async_set("sensor.supply", "unavailable")
    await hass.async_block_till_done()
    assert model.rise is not None and model.previous.water is None
    hass.states.async_set("sensor.wall", "unavailable")
    await hass.async_block_till_done()
    assert not model.rise and not model.previous
    assert model.last_skipped["reason"] == "temperature"
    assert manager.learning.data()[key]["last_skipped"] == model.last_skipped
    hass.states.async_set("sensor.wall", "19.2")
    await hass.async_block_till_done()
    assert model.previous.air == 19.2
    hass.states.async_set("binary_sensor.window", "on")
    await hass.async_block_till_done()
    assert not model.previous
    hass.states.async_set("binary_sensor.window", "off")
    await hass.async_block_till_done()
    await manager.ctrl.async_mode(key, True)
    await hass.async_block_till_done()
    assert not model.previous
    assert len(orders) == 1
    for i, m in enumerate(manager.learning.models.values()):
        rise(m, 1, 35 + i)
    other_model = manager.learning.models["room_1"]
    other_model.observe(Reading(2 * DAY, 19.9, 18, False))
    other_model.observe(Reading(2 * DAY + MINUTE, 19.9, 20, True))
    await request(hass, "reset_learning", room_id=key, revision=manager.revision)
    assert not manager.learning.summary()[key]["count"]
    assert manager.learning.summary()[key]["last_skipped"] is None
    assert manager.learning.summary()["room_1"]["minutes"] == 36
    assert len(orders) == 1 and manager.ctrl.status[key]["manual"]
    assert await hass.config_entries.async_reload(entry.entry_id)
    manager = entry.runtime_data
    assert not manager.learning.summary()[key]["count"]
    assert manager.learning.summary()["room_1"]["minutes"] == 36
    assert manager.learning.replay is None
    assert manager.learning.summary()["room_1"]["last_skipped"] == {
        "time": 2 * DAY + MINUTE,
        "reason": "small_gap",
    }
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
    attrs = {**hass.states.get(entity).attributes, "current_temperature": 17}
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
            assert (manager.learning.models["room_0"].rise is not None) == observe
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
            WATER: "sensor.flow",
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
    for minute, value in (
        (-2, "30"),
        (5, "50"),
        (15, "unavailable"),
        (20, "40"),
        (42, "90"),
    ):
        save("sensor.flow", value, minute)
    save("sensor.wall", "18", -2)
    for minute, target in ((-1, 18), (0, 20)):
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
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    await learning_store(hass, entry.entry_id).async_remove()
    assert await hass.config_entries.async_setup(entry.entry_id)
    observer = entry.runtime_data.learning
    assert observer.replay
    await observer.replay
    stats = observer.summary()["room_0"]
    assert stats["minutes"] == pytest.approx(40, abs=0.1)
    assert stats["recent"][0]["outdoor"] == 4
    assert "water_max" not in stats["recent"][0]
    assert stats["recent"][0]["water_mean"] == pytest.approx(41.43, abs=0.02)
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data.learning.replay is None
    assert entry.runtime_data.learning.summary()["room_0"]["count"] == 1


def test_only_air_readings_time_levels_and_review():
    start = dt_util.utcnow()
    room = {
        "id": "office",
        "climate": "climate.office",
        "temperature_sensor": "sensor.air",
        "contacts": [],
    }
    cfg = {"rooms": [room], WATER: "sensor.flow"}

    def cycle(extra):
        model = RoomModel()
        states = {}
        for minute in (-1, 0, *extra, 20, 25, 30):
            stamp = start + timedelta(minutes=minute)
            target = 18 if minute in (-1, 30) else 21
            if minute in (-1, 0, 30):
                states[room["climate"]] = State(
                    room["climate"],
                    "heat",
                    {
                        "temperature": target,
                        "current_temperature": 18.5,
                        "hvac_action": "heating",
                    },
                    last_updated=stamp,
                    last_reported=stamp,
                )
            if minute in (-1, 20):
                states["sensor.air"] = State(
                    "sensor.air",
                    "18" if minute < 0 else "19",
                    last_updated=stamp,
                    last_reported=stamp,
                )
            states["sensor.flow"] = State(
                "sensor.flow", str(40 + minute), last_updated=stamp, last_reported=stamp
            )
            _observe(
                model,
                room,
                cfg,
                states.get,
                stamp.timestamp(),
                {"target": target, "actual": target, "manual": False},
                live=True,
            )
            if 15 <= minute < 20:
                assert "gain_15" not in model.rise.early
        row = model.history["partials"][0]
        assert row["valve"] == 18.5
        assert row["gain_15"] == 0.75
        return row["levels"]

    assert cycle([]) == cycle([5, 10, 15, 19]) == {"18.5": 10, "19.0": 20}


@pytest.mark.parametrize("water", [None, 48])
def test_review_changes_only_remaining_time_with_actual_gain(water):
    model = RoomModel()
    for day in range(5):
        rise(model, day, 45, water=water, heating=True)
    for air, expected in ((18.4, 45), (18, 52.5), (19.9, 30)):
        current = RoomModel(model.history)
        for t, temp in ((-1, 18), (0, 18), (15, air)):
            current.observe(
                Reading(
                    6 * DAY + t * MINUTE,
                    temp,
                    18 if t < 0 else 20,
                    True,
                    18.5,
                    4,
                    water,
                )
            )
        stats = current.summary()
        assert stats["current"]["minutes"] == 45
        assert stats["revised"]["minutes"] == expected
        assert stats["count"] == 5
    for row in model.history["cycles"]:
        del row["gain_15"]
    rise(model, 7, 45, water=water, heating=True)
    latest = model.history["cycles"][-1]
    assert latest["estimate"] == 45 and latest["revised_estimate"] is None


def test_forecast_recency_confidence_and_cooling():
    model = RoomModel()
    for i, day in enumerate((0, 1, 2, 60, 61)):
        rise(model, day, 60 if i < 3 else 30)
    assert rise(model, 62, 30)["minutes"] == 30
    for day in range(63, 67):
        rise(model, day, 30)
    assert rise(model, 67, 30)["confidence"] == "high"
    varied = RoomModel()
    for day, duration in enumerate((25, 28, 40, 55, 59)):
        rise(varied, day, duration)
    assert rise(varied, 6)["confidence"] == "low"

    rows = model.history["cooling"]
    for gap in (1, 5, 10, 15, 20):
        rows.append(dict(time=gap, air=20, outdoor=20 - gap, rate=0.02 * gap))
    point = Reading(70 * DAY, 20, 20, False, outdoor=10)
    model.observe(point)
    assert model.summary()["cooling_now"] is None
    rows.append(dict(time=30, air=20, outdoor=0, rate=4))
    assert model.summary()["cooling_now"] == 0.2
    model.observe(Reading(point.time + MINUTE, 20, 20, False, outdoor=0))
    assert model.summary()["cooling_now"] == 0.4
    model.observe(Reading(point.time + 2 * MINUTE, 20, 20, False, outdoor=23))
    assert model.summary()["cooling_now"] == 0
    model.interrupt()
    assert model.summary()["cooling_now"] is None


def test_slow_heat_needs_independent_cycles_and_uninterrupted_activity():
    model = RoomModel()
    for day in range(4):
        rise(model, day, heating=True)

    def sample(day, minute, air=18, heating=True, water=None):
        model.observe(
            Reading(day * DAY + minute * MINUTE, air, 20, heating, 18.5, 4, water)
        )
        return model.slow_heating

    assert sample(5, 0) is sample(5, 40) is None
    rise(model, 6, heating=True)
    assert sample(7, 0) is sample(7, 29) is None
    model.observe(
        Reading(7 * DAY + 30 * MINUTE, 18, 20, True, air_time=7 * DAY + 25 * MINUTE)
    )
    assert model.slow_heating is None  # A timer alone cannot prove stagnation.
    assert sample(7, 30, water=19) == "cold_water"
    assert sample(7, 31, water=47) == "warm_water"
    assert sample(7, 32, air=18.3) is None
    assert sample(7, 33, heating=False) is None
    assert sample(7, 35) is sample(7, 62) is None
    assert sample(7, 66) == "slow"
    assert sample(7, 67, heating=None) is None
    assert sample(7, 68) is sample(7, 118) is None
    assert sample(7, 150) == "slow"
    model.pending_drop(Reading(7 * DAY + 151 * MINUTE, 18, 17, False))
    assert model.slow_heating is None
    model.interrupt("opening")
    assert model.check is None


def test_idle_time_is_not_evidence_for_a_heating_revision():
    model = RoomModel()
    for day in range(5):
        rise(model, day, heating=True, water=None)
    for t in (-1, 0, 12, 15):
        model.observe(Reading(6 * DAY + t * MINUTE, 18, 18 if t < 0 else 20, t >= 12))
    assert model.summary()["current"]["minutes"] == 40
    assert model.summary()["revised"] is None
    assert not model.rise.early


@pytest.mark.parametrize("tick", [True, False])
def test_level_held_by_four_hours_survives_late_tick(tick):
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 18, False))
    for t in range(0, 231, 30):
        model.observe(Reading(t * MINUTE, 18, 22, True))
    model.observe(Reading(235 * MINUTE, 19, 22, True))
    if tick:
        model.observe(Reading(240 * MINUTE, 19, 22, True, air_time=235 * MINUTE))
    model.observe(Reading(245 * MINUTE, 20, 22, True))
    row = model.history["cycles"][0]
    assert row["levels"] == {"18.5": 222.5, "19.0": 235}
    assert row["final_air"] == 19 and row["minutes"] is None


@pytest.mark.parametrize("tick", [True, False])
@pytest.mark.parametrize("pending", [True, False])
def test_drop_at_confirmation_keeps_the_same_complete_cycle(tick, pending):
    model = RoomModel()
    model.observe(Reading(-MINUTE, 18, 18, False))
    model.observe(Reading(0, 18, 20, True))
    model.observe(Reading(30 * MINUTE, 20, 20, False))
    if tick:
        model.observe(Reading(35 * MINUTE, 20, 20, False))
    drop = Reading(35 * MINUTE, 20, 18, False)
    if pending:
        model.pending_drop(drop)
        drop = Reading(36 * MINUTE, 20.1, 18, False)
    model.observe(drop)
    stats = model.summary()
    assert stats["reached"] == stats["count"] == 1 and not stats["partials"]
    assert stats["minutes"] == 30 and stats["speed"] == 4
    assert stats["recent"][0]["heating_minutes"] == 30
