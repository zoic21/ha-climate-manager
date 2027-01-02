"""Numerical checks against an independent continuous-time room and real deadlines."""

from math import exp, log

import pytest

from custom_components.climate_manager.physics import confidence, replay_forecasts
from custom_components.climate_manager.preheat import Comfort
from custom_components.climate_manager.thermal import (
    DAY,
    HORIZON,
    MINUTE,
    Reading,
    RoomModel,
)


def temperature(minutes, air, outside, power, k, tau):
    """Exact solution of dT/dh = P (1 - exp(-60h/tau)) - k (T - Text)."""
    decay = exp(-k * minutes / 60)
    equilibrium = outside + power / k
    ideal = equilibrium + (air - equilibrium) * decay
    if not tau:
        return ideal
    return ideal - power * (decay - exp(-minutes / tau)) / (60 / tau - k)


def train(*, tau=10, slope=0, step=5):
    m = RoomModel()
    for i, outside in enumerate([-5, 5, 12, 0, 9, 3, -4, 7, 10, 5, 1, 6], 1):
        m.interrupt()
        for minute in range(0, 91, step):
            air = outside + (20 - outside) * exp(-0.05 * minute / 60)
            m.observe(Reading(i * DAY + minute * MINUTE, air, 15, False, outside))
        for t in range(0, 61, step):
            air = temperature(t, 18, outside, 2.5 + slope * (outside - 5), 0.05, tau)
            m.observe(Reading(i * DAY + (100 + t) * MINUTE, air, 23, t < 60, outside))
    return m


@pytest.mark.parametrize("tau", [0, 5, 10, 15, 20, 30, 45, 60])
@pytest.mark.parametrize("slope", [0, -0.05])
def test_identify_room_from_heat_and_rest_then_predict_other_starting_temperatures(
    tau, slope
):
    room = train(tau=tau, slope=slope)
    model = room.summary()["model"]
    assert model["loss"] == pytest.approx(0.05)
    assert model["reference"] == 5
    assert model["power"] == pytest.approx(2.5, abs=0.002)
    assert model["weather_slope"] == pytest.approx(slope, abs=0.001)
    assert model["inertia"] == tau
    for outside in (-5, 5, 12):
        power = 2.5 + slope * (outside - 5)
        for air in (17, 19, 20):
            minutes = room.predict(Reading(13 * DAY, air, air + 1, False, outside))
            assert 0 < minutes <= 240
            actual = temperature(minutes, air, outside, power, 0.05, tau)
            assert actual == pytest.approx(air + 1, abs=0.005)
    restored = RoomModel(room.history)
    assert restored.summary()["model"] == model


@pytest.mark.parametrize(
    ("outdoor", "input_rate", "loss"),
    [(5, 2.5, 0.75), (0, 2.75, 1), (-50, 3, 3.5), (22, 2, 0)],
)
def test_full_output_balance_uses_current_weather_and_keeps_negative_net_rates(
    outdoor, input_rate, loss
):
    room = train(slope=-0.05)
    room.observe(Reading(13 * DAY, 20, 20, False, outdoor))
    data = room.summary()
    assert data["reading"]["outdoor"] == outdoor
    assert data["balance"] == pytest.approx(
        dict(power=input_rate, loss=loss, net=input_rate - loss, loss_per_10=0.5),
        abs=0.003,
    )
    assert data["model"]["inertia_samples"] == 12
    assert data["confidence_reason"] is None


def test_learning_confidence_distinguishes_heat_rest_and_missing_samples():
    room = RoomModel()
    compact = room.summary(compact=True)
    assert compact["heating_confidence"] is compact["cooling_confidence"] is None
    room = train()
    compact = room.summary(compact=True)
    assert compact["heating_confidence"] == compact["cooling_confidence"] == "high"
    room.observe(Reading(13 * DAY, 20, 19, False, 5))
    assert room.summary()["current"]["confidence"] == compact["cooling_confidence"]
    room.observe(Reading(13 * DAY + MINUTE, 20, 19, False))
    compact = room.summary(compact=True)
    assert compact["cooling_confidence"] == "low"
    assert room.summary()["current"]["confidence"] == compact["cooling_confidence"]
    # Without the outdoor correction the same 12 net speeds have ~14% spread.
    assert compact["heating_confidence"] == "medium"
    room.observe(Reading(13 * DAY + 2 * MINUTE, 20, 19, False, 5))
    assert room.summary(compact=True)["heating_confidence"] == "high"
    assert room.summary(compact=True)["cooling_confidence"] == "high"


def test_verified_forecasts_gradually_offset_dispersion():
    def quality(spread, checked, error):
        samples = [(i, 1 + (i % 3 - 1) * spread) for i in range(18)]
        checks = [(0, error if i >= 18 - checked else None) for i in range(18)]
        return confidence(samples, 1, len(samples), checks)

    results = [quality(0.3245, n, 0.1) for n in range(4, 12)]
    assert results[0].error is None
    # Regularity is 35.1%. Without verified forecasts it has a 60% weight,
    # after ten checks it has a 10% weight. Prior and final scores are 61.06 and 93.51.
    assert [q.score for q in results] == pytest.approx(
        [0.6106 + (0.9351 - 0.6106) * min(i, 6) / 6 for i in range(8)], abs=1e-6
    )
    assert [q.level for q in results] == ["medium"] * 6 + ["high"] * 2
    assert quality(0.6541, 4, 0).level == "low"
    assert quality(0.6541, 10, 0.05).level == "high"
    assert quality(0.01, 10, 0.25).level == "medium"
    assert quality(0.01, 10, 0.2501).reason == "forecast_error"


@pytest.mark.parametrize(
    ("error", "score", "level"),
    [
        (0.10, 0.9351, "high"),
        (0.1001, 0.93482, "high"),
        (0.1036, 0.92502, "high"),
        (0.175, 0.7251, "medium"),
        (0.25, 0.5151, "medium"),
        (0.2501, 0.51482, "low"),
    ],
)
def test_heating_and_cooling_use_the_same_accuracy_after_restart(error, score, level):
    # Known median rates of 1 °C/h and 0.03/h with 32.45% relative scatter.
    # Use full-precision samples so probe rounding does not affect the test.
    heating, cooling, peaks = [], [], []
    for day, rate in enumerate([0.6755, 1, 1.3245] * 6, 1):
        stamp = day * DAY
        heating.append(
            dict(
                started=stamp - 3600,
                time=stamp,
                speed=rate,
                gain=rate,
                minutes=60,
                rates={"1.0": rate},
            )
        )
        cooling.append(
            dict(
                time=stamp + 7200,
                air=21.001,
                outdoor=1.001,
                rate=20 * (1 - exp(-0.03 * rate)),
            )
        )
        peaks.append(dict(time=stamp + 1200, lag=20, gain=0.4))
        if day > 8:
            heating[-1]["net_error"] = cooling[-1]["forecast_error"] = error

    room = RoomModel(dict(heating=heating, cooling=cooling, peaks=peaks))
    data = room.summary()
    allowed = level != "low"
    for mode in ("heating", "cooling"):
        q = data["diagnostics"][mode]
        assert q["spread"] == pytest.approx(0.3245)
        assert q["checked"] == 10 and q["error"] == error
        assert q["level"] == level
        assert q["score"] == pytest.approx(score)
        assert q["reason"] == (None if allowed else "forecast_error")
    assert data["ready"] is allowed
    assert room.predict(Reading(19 * DAY, 18, 19, False)) == (60 if allowed else None)
    point = Reading(19 * DAY, 20.9, 21, True, 1)
    assert room.can_coast(point, 20 * MINUTE) is allowed


@pytest.mark.parametrize("outdoor", [None, 5])
def test_slow_rise_rounded_to_tenths_preserves_the_estimate(outdoor):
    room = RoomModel()
    for day, duration in enumerate([15, 20, 25, 30] * 3):
        start = 19.001 + 0.01 * day
        for minute in range(0, duration + 1, 5):
            air = round(start + 0.3 * minute / 60, 1)
            room.observe(
                Reading(
                    day * DAY + minute * MINUTE, air, 20, minute < duration, outdoor
                )
            )
    data = room.summary()
    assert data["heating_confidence"] == "high"
    assert data["confidence_checks"] == 7
    assert data["confidence_error"] == pytest.approx(0.025)
    assert room.predict(Reading(13 * DAY, 19.5, 20, False, outdoor)) == 100
    # Existing installations have no saved errors. Rounding still applies,
    # without using the fitted model to grade its own training observations.
    for row in room.history["heating"]:
        row.pop("net_error", None)
        row.pop("forecast_error", None)
    restored = RoomModel(room.history).summary()
    assert restored["confidence_error"] is None and restored["confidence_checks"] == 0
    assert restored["heating_confidence"] == "high"


def test_frozen_forecast_survives_intermediate_updates_and_late_stop():
    room = RoomModel()
    for day in range(5):
        room.observe(Reading(day * DAY, 18, 21, True, 5))
        room.observe(Reading(day * DAY + 15 * MINUTE, 18.5, 21, False, 5))
    # This run outweighs the old ones. Re-fitting mid-run would erase the error.
    start = 120 * DAY
    room.observe(Reading(start, 18, 21, True, 5))
    for minute in (15, 30):
        room.observe(Reading(start + minute * MINUTE, 18 + minute / 15, 21, True, 5))
        assert room.summary()["confidence_checks"] == 0
    assert room.summary()["speed"] == 4
    room.observe(Reading(start + 31 * MINUTE, 20, 21, False, 5, start + 30 * MINUTE))
    row = room.history["heating"][-1]
    assert row["forecast_error"] == row["net_error"] == 1
    assert room.summary()["confidence_checks"] == 1
    assert RoomModel(room.history).summary()["confidence_checks"] == 1


@pytest.mark.parametrize("interruption", ["restart", "target"])
def test_interrupted_heating_does_not_grade_a_partial_forecast(interruption):
    room = train()
    start = 13 * DAY
    before = room.summary()["confidence_checks"]
    room.observe(Reading(start, 18, 21, True, 5))
    if interruption == "restart":
        room.observe(Reading(start + 15 * MINUTE, 18.2, 21, True, 5))
        room = RoomModel(room.history)
        room.observe(Reading(start + 20 * MINUTE, 18.3, 21, True, 5))
    else:
        room.observe(Reading(start + 5 * MINUTE, 18.1, 22, True, 5))
    room.observe(
        Reading(
            start + 40 * MINUTE, 19, 22 if interruption == "target" else 21, False, 5
        )
    )
    assert room.summary()["confidence_checks"] == before
    last = room.history["heating"][-1]
    assert last["started"] == start and last["gain"] > 0
    assert "forecast_error" not in last and "net_error" not in last


def test_weather_errors_and_fallback_are_separate_and_optional_on_restore():
    room = train()
    for row in room.history["heating"][-7:]:
        row.update(net_error=0.4, forecast_error=0.15)
    room.history["heating"][-1].update(net_error=-1, forecast_error="invalid")
    restored = RoomModel(room.history)
    restored.observe(Reading(13 * DAY, 18, 21, True, 5))
    data = restored.summary()
    assert data["count"] == 12 and data["confidence_checks"] == 6
    assert data["confidence_error"] == 0.15 and data["heating_confidence"] == "high"
    restored.observe(Reading(13 * DAY + MINUTE, 18, 21, True))
    data = restored.summary()
    assert (
        data["confidence_error"] == 0.4
        and data["confidence_reason"] == "forecast_error"
    )
    assert data["current"]["confidence"] == data["heating_confidence"] == "low"


def test_stable_old_speed_cannot_hide_recent_misses_or_prevent_recovery():
    room = RoomModel()
    for day, gain in enumerate([0.5] * 20 + [0.1] * 5 + [0.5] * 5):
        room.observe(Reading(day * DAY, 18, 21, True))
        room.observe(Reading(day * DAY + 15 * MINUTE, 18 + gain, 21, False))
        if day == 20:
            assert room.summary()["heating_confidence"] == "high"
        if day == 24:
            room = RoomModel(room.history)
            data = room.summary()
            assert data["speed"] == 2 and data["learned"] and not data["ready"]
            assert data["confidence_checks"] == 10 and data["confidence_error"] == 0.4
            assert data["confidence_reason"] == "forecast_error"
            assert room.predict(Reading(day * DAY + 3600, 18, 19, False)) is None
    assert room.summary()["heating_confidence"] == "high"
    assert room.predict(Reading(31 * DAY, 18, 19, False)) == 30


def test_cooling_accuracy_is_independent_of_heat_and_requires_outdoor():
    room = RoomModel()
    for day, drop in enumerate([0.1, 0.2, 0.3] * 5 + [1.0] * 5):
        for minute in (0, 30, 60, 90):
            air = 20 - drop * max(0, minute - 30) / 60
            room.observe(Reading(day * DAY + minute * MINUTE, air, 17, False, 5))
        if day == 14:
            data = room.summary()
            assert data["cooling_confidence"] == "high"
            assert data["confidence_checks"] == 10 and data["confidence_error"] == 0.1
    data = room.summary()
    assert data["heating_confidence"] is None
    assert data["current"]["confidence"] == data["cooling_confidence"] == "low"
    assert data["confidence_reason"] == "forecast_error"
    room.observe(Reading(20 * DAY, 19, 17, False))
    assert room.summary()["confidence_reason"] == "no_outdoor"
    assert room.summary()["confidence_error"] is None
    details = room.summary()["diagnostics"]
    assert details["heating"]["total"] == 0 and details["heating"]["level"] is None
    assert details["cooling"]["reason"] == "no_outdoor"
    assert details["cooling"]["checked"] == 10
    assert details["cooling"]["error"] == data["confidence_error"]
    assert details["cooling"]["score"] < 0.50
    assert details["cooling"]["usable"] == 20


def test_missing_context_does_not_invent_zero_losses_or_deduct_them_twice():
    room = train(tau=0)
    room.observe(Reading(13 * DAY, 20, 19, False))
    data = room.summary()
    assert data["confidence_reason"] == "no_outdoor"
    assert data["balance"]["loss"] is data["balance"]["power"] is None
    assert data["balance"]["loss_per_10"] == pytest.approx(0.5)
    assert data["balance"]["net"] == pytest.approx(data["speed"], abs=0.005)
    # Older heating observations can be net only, even when losses are known.
    for row in room.history["heating"]:
        row.pop("outdoor")
    restored = RoomModel(room.history)
    restored.observe(Reading(14 * DAY, 20, 20, False, 5))
    balance = restored.summary()["balance"]
    assert balance["loss"] == pytest.approx(0.75)
    assert balance["power"] is None
    assert balance["net"] == data["balance"]["net"]
    restored.interrupt("Pilotage manuel")
    assert restored.summary()["balance"]["loss"] is None


def test_flat_observations_are_distinct_from_missing_data():
    room = RoomModel()
    empty = room.summary()
    assert set(empty["balance"].values()) == {None}
    assert empty["model"]["inertia_samples"] == 0
    assert empty["max_gain"] is None
    room = train(tau=0)
    room.history["cooling"] = [
        dict(time=i, rate=0, air=20, outdoor=5) for i in range(5)
    ]
    room.observe(Reading(13 * DAY, 20, 20, False, 5))
    data = room.summary()
    assert data["balance"]["loss"] == 0
    assert data["balance"]["power"] == data["balance"]["net"]
    assert data["model"]["inertia_samples"] == 12 and data["model"]["inertia"] == 0
    room.history["cooling"].pop()
    data = room.summary()
    assert data["balance"]["loss"] is data["balance"]["power"] is None


@pytest.mark.parametrize("hours", [1, 2, 4])
def test_forecast_every_minute_from_cold_and_hot_radiators(hours):
    history = train(slope=-0.05).history
    for outside in (-5, 5, 12):
        power = 2.5 - 0.05 * (outside - 5)
        for elapsed in (0, 25):
            air = temperature(elapsed, 18, outside, power, 0.05, 10)
            origin = dict(
                at=13 * DAY * 1000, air=air, target=21, outdoor=outside, elapsed=elapsed
            )
            (curve,) = replay_forecasts(history, [origin], hours)
            expected = [
                min(21, temperature(t + elapsed, 18, outside, power, 0.05, 10))
                for t in range(hours * 60 + 1)
            ]
            assert curve == pytest.approx(expected, abs=0.003)


def test_forecast_starts_with_remaining_heat_then_cools_to_the_target():
    history = train().history
    history["peaks"] = [dict(gain=0.4, lag=20, time=i) for i in range(5)]
    origin = dict(at=13 * DAY * 1000, air=20, target=19, outdoor=5, stopped=10)
    (curve,) = replay_forecasts(history, [origin], 4)
    assert curve[0] == 20
    assert curve[10] == 20.2
    assert curve[70] == pytest.approx(5 + 15.2 * exp(-0.05), abs=0.0001)
    assert curve[-1] == min(curve) == 19


def test_forecast_does_not_learn_from_later_observations():
    history = train().history
    at = 13 * DAY * 1000
    origin = dict(at=at, air=18, target=21, outdoor=5)
    (expected,) = replay_forecasts(history, [origin], 1)
    # Only four rises at the first start. The stronger future heating must
    # affect the last start alone, even when all are requested in one batch.
    history["heating"] += [
        dict(row, speed=4, time=14 * DAY) for row in history["heating"]
    ]
    early, now, later = replay_forecasts(
        history,
        [dict(origin, at=5 * DAY * 1000), origin, dict(origin, at=15 * DAY * 1000)],
        1,
    )
    assert early is None
    assert now == expected
    assert later[-1] > now[-1]


def test_preheat_depends_on_actual_temperature_weather_and_radiator_state():
    room = train()

    def estimate(air, outside):
        return room.predict(Reading(13 * DAY, air, air + 1, False, outside))

    assert estimate(19, -5) > estimate(19, 5) > estimate(19, 12)
    assert estimate(20, 5) > estimate(17, 5)
    assert estimate(19, 5) == pytest.approx(47.6, abs=0.1)
    assert estimate(19, None) > 0
    assert estimate(19, -40) is None  # heat input below the losses
    room.observe(Reading(13 * DAY, 18, 19, True, 5))
    hot = Reading(13 * DAY + 40 * MINUTE, 19, 20, True, 5)
    assert room.predict(hot) < estimate(19, 5) - 10
    compensated = train(slope=-0.05)
    assert (
        compensated.predict(Reading(13 * DAY, 19, 20, False, -5))
        < estimate(19, -5) - 10
    )


def test_old_rises_do_not_validate_stalled_cycles_with_outdoor_data():
    room = train(tau=0)
    for row in room.history["heating"]:
        row.pop("outdoor")
    # Old cycles have no weather. All five paired runs only offset the losses.
    for day in range(13, 18):
        room.observe(Reading(day * DAY, 18, 20, True, 5))
        room.observe(Reading(day * DAY + 15 * MINUTE, 18, 20, False, 5))
    assert room.summary()["learned"]
    assert not room.summary()["ready"]
    assert room.predict(Reading(18 * DAY, 18, 19, False, 10)) is None


def test_deadline_accounts_for_cooling_before_start_and_lower_setpoint():
    room = train(tau=0)
    reading = Reading(13 * DAY, 19, 20, False, 5)
    immediate = room.predict(reading)
    assert room.predict(reading, remaining=5, floor=17) == immediate
    assert room.predict(reading, remaining=120, floor=19) == immediate
    lead = room.predict(reading, remaining=120, floor=17)
    assert lead > immediate

    def arrival(lead):
        air = 5 + 14 * exp(-0.05 * (120 - lead) / 60)
        return temperature(lead, air, 5, 2.5, 0.05, 0)

    assert arrival(lead) == pytest.approx(20, abs=0.015)
    assert arrival(lead - 1) < 20
    # The current thermostat already heats the room to 19 °C.
    active = Reading(13 * DAY, 18, 20, True, 5)
    assert room.predict(active, remaining=120, floor=19) == pytest.approx(
        immediate, abs=0.05
    )


def test_current_cooling_counts_only_the_remaining_post_stop_gain():
    room = train()
    room.history["peaks"] = [dict(gain=0.4, lag=20, time=i) for i in range(5)]
    room.observe(Reading(13 * DAY, 20, 20, True, 5))
    room.observe(Reading(13 * DAY + MINUTE, 20, 19, False, 5))
    first = room.summary()["current"]["minutes"]
    assert first == pytest.approx(20 + 60 * log(15.4 / 14) / 0.05, abs=0.01)
    room.observe(Reading(13 * DAY + 11 * MINUTE, 20.2, 19, False, 5))
    assert room.summary()["current"]["minutes"] == pytest.approx(first - 10, abs=0.01)


def attempt(log, day, actual, *, forecast=45, maximum=120, target=20):
    due = day * DAY
    plan = log.plan(
        due - maximum * MINUTE, due, target, maximum * MINUTE, lambda: forecast
    )
    sent = plan["start"]
    plan = log.plan(sent, due, target, maximum * MINUTE, lambda: forecast)
    log.sent(plan, sent)
    status = dict(target=target, enabled=True, source="preheat", preheat=plan)
    for delay in [*range(0, actual, 15), actual, actual + 5]:
        stamp = sent + delay * MINUTE
        air = target if delay >= actual else target - 1
        log.observe(stamp, status, Reading(stamp, air, target, delay >= 20))
    return plan


def test_repeatable_twenty_minute_delay_is_corrected_without_accumulation():
    log = Comfort()
    delays = []
    for day in range(1, 10):
        plan = attempt(log, day, 65)
        delays.append(plan["minutes"])
        assert plan["baseline"] == 45
        log = Comfort(log.data())
    assert delays == [45, 45, 45, 57, 61, 65, 65, 65, 65]
    assert log.rows[-1].arrival == log.rows[-1].due
    assert log.correction(21) == 0
    assert log.plan(10 * DAY, 10 * DAY + MINUTE, 20, 3600, lambda: 0)["state"] == "warm"
    assert (
        log.plan(10 * DAY, 10 * DAY + MINUTE, 20, 3600, lambda: None)["state"]
        == "unavailable"
    )


def test_maximum_advance_and_interrupted_orders_do_not_teach_a_false_delay():
    log = Comfort()
    for day in range(1, 7):
        assert attempt(log, day, 45, maximum=30)["minutes"] == 45
    assert log.summary()["error"] == 15
    assert log.correction(20) == 0
    for day in range(7, 15):
        stamp = day * DAY
        plan = log.plan(stamp, stamp + 60, 20, 3600, lambda: 45)
        log.sent(plan, stamp)
        log.interrupt()
    assert log.correction(20) == 0


@pytest.mark.parametrize(
    ("actual", "forecast", "expected"), [(130, 45, 75), (5, 45, 22.5), (239, 230, 239)]
)
def test_correction_is_bounded(actual, forecast, expected):
    log = Comfort()
    for day in range(1, 7):
        plan = attempt(log, day, actual, forecast=forecast, maximum=HORIZON // MINUTE)
    assert plan["minutes"] == expected
    if actual > forecast:
        longer = log.plan(7 * DAY, 7 * DAY + HORIZON, 20, HORIZON, lambda: 235)
        assert longer["minutes"] == 240


def test_stale_wall_sample_cannot_confirm_a_thermal_arrival():
    log = Comfort()
    plan = log.plan(DAY, DAY + 60, 20, 3600, lambda: 45)
    log.sent(plan, DAY)
    status = dict(target=20, enabled=True, source="preheat", preheat=plan)
    for minute in (10, 15, 20):
        stamp = DAY + minute * MINUTE
        assert not log.observe(
            stamp, status, Reading(stamp, 20, 20, True, air_time=DAY + 10 * MINUTE)
        )
    assert log.observe(stamp + MINUTE, status, Reading(stamp + MINUTE, 20, 20, False))
    assert log.rows[-1].arrival == DAY + 10 * MINUTE


def test_slow_irregular_cooling_can_be_accurate():
    room = RoomModel()
    for day, drop in enumerate([0.01, 0.06, 0.11] * 6):
        for minute in (0, 30, 60, 90):
            air = 20 - drop * max(0, minute - 30) / 60
            room.observe(Reading(day * DAY + minute * MINUTE, air, 17, False, 5))
    quality = room.summary()["diagnostics"]["cooling"]
    assert quality["spread"] == pytest.approx(0.7504, abs=0.0001)
    assert quality["error"] == 0.05 and quality["checked"] == 10
    assert quality["score"] == 0.90 and quality["level"] == "high"


def test_validation_weights_and_fallback_do_not_multiply_one_trial():
    # Dispersion of 50% gives 40 points initially, 20 plus accuracy at maturity.
    samples = [(i, 1 + (i % 3 - 1) * 0.5) for i in range(12)]

    def quality(n, end=None, **errors):
        checks = [(0, end if i < n else None) for i in range(12)]
        validation = {key: {"count": n, "median": v} for key, v in errors.items()}
        return confidence(samples, 1, len(samples), checks, validation)

    perfect = dict(error_30=0, error_60=0.1, arrival_error=10)
    for n in range(4, 11):
        q = quality(n, 0, **perfect)
        assert q.score == pytest.approx(0.40 + 0.50 * (n - 4) / 6, abs=1e-6)
        assert q.score == quality(n, **perfect).score == quality(n, 0).score
    assert quality(10, 0.25, **perfect).level == "high"
    assert quality(10, 0.2501, **perfect).reason == "forecast_error"
    assert quality(10, 0, error_30=0.35).score == 0.75
    assert quality(10, 0, error_60=0.35).score == 0.65
    assert quality(10, 0, arrival_error=40).score == 0.60
    assert quality(10, 0, arrival_error=25).score == 0.75
    assert quality(10, 0, error_60=1, arrival_error=60).reason == "accuracy"
    assert quality(5, 0.1265).reason == "variable"


def test_irregular_room_grades_real_horizons_in_both_modes_after_replay():
    # Synthetic rates reproduce the two spreads in the diagnostic.
    room = RoomModel()
    for i in range(15):
        stamp = (i + 1) * DAY
        if i < 14:
            rate = 0.47 * (1 + (i % 3 - 1) * 0.4952)
            room.history["heating"].append(
                dict(
                    started=stamp - 3600,
                    time=stamp,
                    speed=rate,
                    gain=rate,
                    minutes=60,
                    rates={"1.0": rate},
                )
            )
        loss = 0.015 * (1 + (i % 3 - 1) * 0.4963)
        room.history["cooling"].append(
            dict(
                time=stamp,
                air=21.001,
                outdoor=1.001,
                rate=20 * (1 - exp(-loss)),
                forecast_error=0.1265 if i >= 10 else None,
            )
        )
        room.history["peaks"].append(dict(time=stamp, lag=20, gain=0.4))

    before = room.summary()["diagnostics"]
    assert before["heating"]["score"] == 0.40576
    assert before["cooling"]["score"] == pytest.approx(0.4748, abs=0.0001)
    assert before["cooling"]["reason"] == "variable"
    start = Reading(16 * DAY, 18, 19, False)
    stop = Reading(16 * DAY, 20.9, 21, True, 1)
    assert room.predict(start) is None and not room.can_coast(stop, 20 * MINUTE)

    # Only the trial history changes. Partial checks share a single origin.
    heat = [dict(time=i * DAY, arrival_error=10.14) for i in range(9)]
    for row in heat[:6]:
        row["error_30"] = 0.06
    for row in heat[:3]:
        row["error_60"] = 0
    room.history["heating_checks"] = heat + [heat[-1].copy()]
    assert room.summary(compact=True)["heating_confidence"] == "medium"
    assert room.summary(compact=True)["cooling_confidence"] == "low"
    room.history["cooling_checks"] = [
        dict(time=i * DAY, error_30=0.08, error_60=0.1, arrival_error=17.34)
        for i in range(10)
    ]
    for model in (room, RoomModel(room.history)):
        data = model.summary()
        hot, cold = (data["diagnostics"][key] for key in ("heating", "cooling"))
        assert hot["checked"] == 0 and hot["arrival_error"]["count"] == 9
        assert hot["error_30"]["count"] == 6 and hot["error_60"]["count"] == 3
        # 5 points at 30 min, 25 × (1 − 0.14/30) on arrival, 3 checks at
        # 60 min yield no points. The remaining coverage uses measured rates.
        assert hot["score"] == 0.616822
        assert cold["score"] == 0.82734
        assert hot["level"] == cold["level"] == "medium"
        assert hot["reason"] is cold["reason"] is None
        assert model.predict(start) and model.can_coast(stop, 20 * MINUTE)


def test_frozen_heating_projection_and_first_crossing_are_interpolated():
    room = RoomModel()
    for day in range(5):
        room.observe(Reading(day * DAY, 18, 21, True))
        room.observe(Reading(day * DAY + 30 * MINUTE, 18.5, 21, False))
    # Frozen rate of 1 °C/h. Measure 0.8 °C/h instead, with no report at
    # either horizon. The new cycle dominates any refit after it starts.
    for minute in (0, 20, 40, 70, 80, 90):
        room.observe(
            Reading(120 * DAY + minute * MINUTE, 18 + minute / 75, 19, minute < 90)
        )
    for model in (room, RoomModel(room.history)):
        q = model.summary()["diagnostics"]["heating"]
        assert q["error_30"] == {
            "median": 0.1,
            "count": 1,
            "bias": 0.1,
            "bias_count": 1,
        }
        assert q["error_60"] == {
            "median": 0.2,
            "count": 1,
            "bias": 0.2,
            "bias_count": 1,
        }
        assert q["arrival_error"] == {
            "median": 15,
            "count": 1,
            "bias": -15,
            "bias_count": 1,
        }
        assert q["checked"] == 1


def test_cooling_forecast_tracks_arrival_beyond_first_hour():
    # The measured room loses 0.5 °C per hour. Predicted hourly decay
    # from 20 °C outdoors at 5 °C is 1 °C in the first hour.
    room = RoomModel(
        {"cooling": [dict(time=i * DAY, air=20, outdoor=5, rate=1) for i in range(5)]}
    )
    for minute in (0, 15, 45, 80, 100, 125):
        room.observe(
            Reading(6 * DAY + minute * MINUTE, 20 - minute / 120, 19, minute == 125, 5)
        )
    q = RoomModel(room.history).summary()["diagnostics"]["cooling"]
    assert q["error_30"]["median"] == pytest.approx(
        abs(5 + (14 * 15) ** 0.5 - 19.75), abs=0.0001
    )
    assert q["error_60"] == {"median": 0.5, "count": 1, "bias": -0.5, "bias_count": 1}
    # The first reading was already idle. Only the trial started after
    # observing at least 30 minutes of cooling has a known phase.
    assert set(q["phases"]) == {"steady"}
    assert q["phases"]["steady"]["error_30"]["count"] == 1
    assert q["arrival_error"] == {
        "median": 60,
        "count": 1,
        "bias": -60,
        "bias_count": 1,
    }


def test_residual_heat_uses_completed_runs_of_similar_duration_only():
    stop = 12 * DAY
    peaks = [
        dict(time=i * DAY, gain=0.1, lag=10, heating_minutes=10) for i in range(5)
    ] + [dict(time=i * DAY, gain=0.6, lag=20, heating_minutes=60) for i in range(5, 11)]
    history = {
        "peaks": peaks,
        "cooling": [dict(time=i * DAY, air=20, outdoor=5, rate=1) for i in range(5)],
        "heating": [],
    }
    origin = dict(at=1000 * stop, air=20, target=17, outdoor=5, stopped=0)
    short = dict(origin, heating_minutes=10)
    general, matched = replay_forecasts(history, [origin, short], 1)
    assert general[10] == 20.3
    assert matched[10] == 20.1
    # Four short runs are insufficient, including when a fifth is in the future.
    later = [dict(peaks[0], time=stop + 1), *peaks[1:]]
    assert replay_forecasts(dict(history, peaks=later), [short], 1) == [general]
    room = RoomModel(history)
    room.observe(Reading(stop - 15 * MINUTE, 19.5, 17, False, 5))
    room.observe(Reading(stop - 10 * MINUTE, 19.5, 22, True, 5))
    room.observe(Reading(stop, 20, 17, False, 5))
    assert room.trial.curve == matched
    assert room.rest.heating_minutes == 10
    for m in range(15, 91, 15):
        room.observe(Reading(stop + m * MINUTE, 20 - m / 120, 17, False, 5))
    assert room.history["peaks"][-1]["heating_minutes"] == 10
    for model in (room, RoomModel(room.history)):
        q = model.summary()["diagnostics"]["cooling"]
        assert q["error_60"]["count"] == q["error_30"]["count"] == 1
        assert q["phases"]["after_heat"]["error_30"] == q["error_30"]
        assert q["error_30"]["bias"] == pytest.approx(matched[30] - 19.75)
        cold = q["phases"]["steady"]["error_60"]
        assert cold["count"] == 1
        assert cold["bias"] == pytest.approx(
            5 + (19.75 - 5) * 14 / 15 - 19.25, abs=1e-4
        )
        assert q["bias"] == cold["bias"]
        assert q["bias_count"] == 1
    # The additional trial is diagnostic only.
    score = room.summary()["diagnostics"]["cooling"]["score"]
    room.history.pop("steady_checks")
    assert room.summary()["diagnostics"]["cooling"]["score"] == score


def test_legacy_errors_without_direction_and_unobserved_start():
    room = RoomModel(
        {
            "cooling_checks": [
                dict(time=1, error_30=0.25),
                dict(time=2, error_30=0.25, bias_30=-0.3),
            ],
            "peaks": [dict(time=1, gain=0.2, lag=5, heating_minutes=-2)],
        }
    )
    q = room.summary()["diagnostics"]["cooling"]
    assert q["error_30"] == {"median": 0.25, "count": 2}
    assert not q["phases"]
    assert "heating_minutes" not in room.history["peaks"][0]
    room.observe(Reading(DAY, 19, 21, True))
    room.observe(Reading(DAY + 10 * MINUTE, 20, 17, False))
    room.observe(Reading(DAY + 40 * MINUTE, 20.25, 17, False))
    assert "heating_minutes" not in room.history["peaks"][-1]


@pytest.mark.parametrize("interrupt", ["target", "gap", "sources", "pause"])
def test_no_extrapolation_past_interruption(interrupt):
    room = RoomModel()
    for day in range(5):
        room.observe(Reading(day * DAY, 18, 21, True))
        room.observe(Reading(day * DAY + 30 * MINUTE, 18.5, 21, False))
    start = 6 * DAY
    room.observe(Reading(start, 18, 19, True))
    room.observe(Reading(start + 10 * MINUTE, 18.5, 19, True))
    if interrupt == "pause":
        room.interrupt()
    room.observe(
        Reading(
            start + (56 if interrupt == "gap" else 40) * MINUTE,
            19.2,
            20 if interrupt == "target" else 19,
            False,
            sources=("other",) if interrupt == "sources" else (),
        )
    )
    assert "heating_checks" not in room.history
