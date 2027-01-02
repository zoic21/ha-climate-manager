"""Comfort adjustments from a known room, a noisy sky and actual valve limits."""

from math import exp
from types import SimpleNamespace

import pytest
from test_solar import NOW, sunny_room

from custom_components.climate_manager.adaptive import AdaptiveTarget
from custom_components.climate_manager.strategy import Heating
from custom_components.climate_manager.thermal import HOUR, MINUTE, RoomModel


def test_cold_and_sun_are_opposed_and_counted_once():
    room = sunny_room()
    decay = 1 - exp(-0.05)
    # Solve the continuous heat balance independently over one hour.
    cold = 15 * decay
    sun = 0.9 / 0.05 * decay
    assert room.comfort_offset(NOW, 20, -5, None) == pytest.approx(cold, abs=0.002)
    assert room.comfort_offset(NOW, 20, 10, 450) == pytest.approx(-sun, abs=0.002)
    assert room.comfort_offset(NOW, 20, -5, 450) == pytest.approx(cold - sun, abs=0.002)
    assert room.comfort_offset(NOW + 12 * HOUR, 20, -5, 450) == pytest.approx(
        cold, abs=0.002
    )
    assert room.comfort_offset(NOW, 20, 18, None) == 0
    assert room.comfort_offset(NOW, 20, None, None) == 0
    assert RoomModel().comfort_offset(NOW, 20, -5, 450) == 0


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
            lambda *_, value=value: value,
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
