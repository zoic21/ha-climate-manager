"""Comfort adjustments from a known room, a noisy sky and actual valve limits."""

from math import exp
from types import SimpleNamespace

import pytest
from test_solar import NOW, sunny_room

from custom_components.climate_manager.adaptive import AdaptiveTarget
from custom_components.climate_manager.physics import ComfortEstimate
from custom_components.climate_manager.strategy import Heating
from custom_components.climate_manager.thermal import HOUR, MINUTE, RoomModel


def test_cold_and_sun_are_opposed_and_counted_once():
    room = sunny_room()
    decay = 1 - exp(-0.05)
    # Solve the continuous heat balance independently over one hour.
    cold = 15 * decay
    sun = 0.9 / 0.05 * decay
    assert room.comfort_estimate(NOW, 20, -5, None).offset == pytest.approx(
        cold, abs=0.002
    )
    assert room.comfort_estimate(NOW, 20, 10, 450).offset == pytest.approx(
        -sun, abs=0.002
    )
    assert room.comfort_estimate(NOW, 20, -5, 450).offset == pytest.approx(
        cold - sun, abs=0.002
    )
    assert room.comfort_estimate(NOW + 12 * HOUR, 20, -5, 450).offset == pytest.approx(
        cold, abs=0.002
    )
    assert room.comfort_estimate(NOW, 20, 18, None).offset == 0
    assert room.comfort_estimate(NOW, 20, None, None).offset == 0
    assert RoomModel().comfort_estimate(NOW, 20, -5, 450).offset == 0

    estimate = room.comfort_estimate(NOW, 20, -5, 450)
    assert estimate.cold == pytest.approx(cold, abs=0.002)
    assert estimate.solar == pytest.approx(sun, abs=0.002)
    assert estimate.cold_status is estimate.solar_status is None
    untrained = RoomModel().comfort_estimate(NOW, 20, -5, 450)
    assert untrained.cold_status == untrained.solar_status == "learning"
    missing = room.comfort_estimate(NOW, 20, None, None)
    assert missing.cold_status == missing.solar_status == "missing"
    assert room.comfort_estimate(NOW, 20, 15, 0) == ComfortEstimate()


def test_explain_the_comparison_before_the_valve_moves():
    adaptive = AdaptiveTarget("home", 20, 1)
    decision = Heating().decide({}, "schedule", "home", 20, None, None)

    def at(minute, cold, solar=0, floor=10, **caps):
        device = SimpleNamespace(attributes=caps)
        adjusted = adaptive.apply(
            decision,
            {},
            device,
            floor,
            NOW + MINUTE * minute,
            lambda *_: ComfortEstimate(cold, solar),
        )
        if adaptive.trace["reason"] == "limits":
            assert adjusted == decision
        else:
            assert adjusted.command["temperature"] == 20 + adaptive.offset
        return adaptive.trace

    initial = at(0, 0.6, 0.250001)
    assert initial["gap"] < initial["threshold"] == 0.35
    assert initial["reason"] == "below"
    assert at(4, 1) is initial
    first = at(5, 0.6, 0.25)
    assert first["reason"] == "confirm" and first["wait_minutes"] == 15
    assert at(10, 0.7)["wait_minutes"] == 10
    assert at(15, 0.7)["wait_minutes"] == 5
    applied = at(20, 0.7)
    assert applied["reason"] == "applied" and applied["previous"] == 0
    assert adaptive.offset == 0.5
    held = at(25, 0, 0.1)
    assert held["previous"] == 0.5 and held["gap"] == -0.6
    assert held["reason"] == "hold" and held["wait_minutes"] == 25
    assert at(30, 0, 1, floor=20.5)["reason"] == "floor"
    assert at(35, 1.2, max_temp=20.5)["reason"] == "valve"
    assert at(40, 1, target_temp_step=2) == {"reason": "limits"}
    assert initial["reason"] == "below" and first["wait_minutes"] == 15


def simulate(readings, tolerance=1, **caps):
    profile = {"temperature": 20, "tolerance": tolerance}
    room = {"profiles": {"home": profile}}
    decision = Heating().decide(room["profiles"], "schedule", "home", 20, None, None)
    adaptive = AdaptiveTarget("home", 20, tolerance)
    device = SimpleNamespace(attributes=caps)
    for minute, value in readings:
        adjusted = adaptive.apply(
            decision,
            room,
            device,
            10,
            NOW + minute * MINUTE,
            lambda *_, value=value: ComfortEstimate(max(value, 0), max(-value, 0)),
        )
        yield adjusted.command["temperature"]


def test_clouds_hysteresis_and_missing_samples():
    sky = [(i * 5, 1 if i % 2 else -1) for i in range(50)]
    assert set(simulate(sky)) == {20}
    assert list(simulate([(0, 1), (5, 1), (25, 1), (30, 1)])) == [20] * 4
    offsets = [0.34] * 6 + [0.36] * 4 + [0.16] * 8 + [0.14] * 4
    values = list(simulate(enumerate_at_five_minutes(offsets)))
    assert values == [20] * 9 + [20.5] * 12 + [20]


def enumerate_at_five_minutes(offsets):
    return [(5 * i, v) for i, v in enumerate(offsets)]


def test_one_step_at_a_time_even_on_complete_weather_reversal():
    values = list(simulate([(m, 3 if m < 20 else -3) for m in range(150)]))
    assert values == [20] * 15 + [20.5] * 30 + [20] * 30 + [19.5] * 30 + [19] * 45
    # Without evidence, return to the center just as gradually.
    offsets = [2] * 10 + [0] * 12
    assert list(simulate(enumerate_at_five_minutes(offsets)))[-1] == 20


@pytest.mark.parametrize(
    ("step", "tolerance", "high", "expected"),
    [
        (None, 0.5, 25, 20.5),
        (0.1, 1.5, 25, 21.5),
        (0.2, 1, 25, 21),
        (0.5, 1.5, 20.5, 20.5),
        (1, 0.5, 25, 20),
        (1, 1, 25, 21),
        (0, 1, 25, 20),
        ("invalid", 1, 25, 20),
    ],
)
def test_valve_and_profile_must_both_support_target(step, tolerance, high, expected):
    values = list(
        simulate(
            enumerate_at_five_minutes([4] * 20),
            tolerance,
            max_temp=high,
            target_temp_step=step,
        )
    )
    assert values[-1] == expected
    assert max(values) <= min(20 + tolerance, high)
