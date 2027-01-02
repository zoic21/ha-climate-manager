"""Solar gain learned from actual resting windows, with an independent heat balance."""

import asyncio
from datetime import UTC, datetime, timedelta
from math import exp, log
from types import SimpleNamespace

import pytest
from benchmark_conditions import setup_rooms
from homeassistant.components.recorder import get_instance
from homeassistant.core import State
from homeassistant.util import dt as dt_util
from test_physics import temperature, train

from custom_components.climate_manager import learning, solar
from custom_components.climate_manager.const import OUTDOOR, SOLAR
from custom_components.climate_manager.learning import _irradiance
from custom_components.climate_manager.physics import replay_forecasts
from custom_components.climate_manager.thermal import (
    DAY,
    HOUR,
    MINUTE,
    Reading,
    RoomModel,
)

LYON = (45.75, 4.85)
START = datetime(2026, 1, 1, 9, 30, tzinfo=UTC).timestamp()
NOW = START + 15 * DAY
SENSOR = "sensor.sunlight"
UNIT = {"unit_of_measurement": "W/m²"}


def sunny_room(levels=(250, 300, 350, 400, 450, 500)):
    room = train()
    room.location = LYON
    for day, watts in enumerate(levels):
        room.interrupt()
        for minute in range(0, 91, 15):
            # An input of 1 °C/h at 500 W/m². Some hours still end cooler.
            hours = (minute - 30) / 60
            equilibrium = 5 + watts / 500 / 0.05
            air = equilibrium + (20 - equilibrium) * exp(-0.05 * hours)
            stamp = START + day * DAY + minute * MINUTE
            room.observe(Reading(stamp, air, 16, False, 5, irradiance=watts))
    room.interrupt()
    return room


def test_solar_input_is_separate_from_radiator_and_losses():
    room = sunny_room()
    rows = room.history["solar"]
    assert len(rows) == 6 and rows[0]["rate"] > 0 > rows[-1]["rate"]
    assert len(room.history["cooling"]) == 15
    # Even abnormally fast daytime heating must not boost the radiator estimate.
    cycle = room.history["heating"][-1]
    room.history["heating"].append(
        dict(cycle, started=START, time=START + HOUR, speed=4)
    )
    room = RoomModel(room.history, LYON)
    point = Reading(NOW, 20, 21, True, 5, irradiance=450)
    room.observe(point)
    assert room.summary()["balance"] == pytest.approx(
        dict(solar=0.9, power=2.5, loss=0.75, net=2.65, loss_per_10=0.5), abs=0.002
    )
    model = room._balance(point)
    for minutes in (1, 15, 60):
        # The sun is immediate. Only radiator power has a 10-minute delay.
        expected = temperature(minutes, 20, 5, 2.5, 0.05, 10)
        expected += 0.9 / 0.05 * (1 - exp(-0.05 * minutes / 60))
        assert model.warming(20, 5, minutes, 0) == pytest.approx(expected, abs=0.002)
    assert room.predict(point) < room.predict(
        Reading(NOW, 20, 21, True, 5, irradiance=0)
    )
    assert room.predict(point, remaining=90, floor=20) < room.predict(point)
    # Above the target, a thermostat cannot cancel free heat.
    expected = 23 - 3 * exp(-0.05)
    assert model.coast(20, 5, 60) == pytest.approx(expected)
    assert model.projection(60, 20, 20, 5)[-1] == pytest.approx(expected, abs=0.0001)
    mild = model.at(NOW, 250)
    assert mild.cooldown(20, 19.8, 5, None) == pytest.approx(
        60 / 0.05 * log((20 - 15) / (19.8 - 15)), abs=0.01
    )
    assert model.at(NOW, 1300).sun() == pytest.approx(1)  # Maximum observed light.
    assert not model.at(NOW + 4 * HOUR, 450).sun()  # Different direction.
    assert not model.at(NOW + 12 * HOUR, 450).sunlight
    assert not model.sun(240)


def test_forecast_does_not_learn_from_later_samples():
    room = sunny_room([450] * 6)
    origins = [
        dict(at=int(t * 1000), air=20, target=16, outdoor=5, irradiance=450)
        for t in (START + 4 * DAY, NOW)
    ]
    before, after = replay_forecasts(room.history, origins, 1, LYON)
    assert before[-1] == pytest.approx(5 + 15 * exp(-0.05), abs=0.0001)
    assert after[-1] == pytest.approx(23 - 3 * exp(-0.05), abs=0.0001)
    origins[-1].pop("irradiance")
    assert replay_forecasts(room.history, origins, 1, LYON)[1] == before


def test_weak_inconsistent_or_insufficient_evidence_keeps_original_model():
    room = sunny_room()
    rows = room.history["solar"]
    assert not solar.learn(rows[:4], LYON, 0.05, None)
    assert not solar.learn(rows[:2] * 3, LYON, 0.05, None)
    assert not solar.learn([dict(r, rate=0.73) for r in rows], LYON, 0.05, None)
    assert not solar.learn(
        rows[:3] + [dict(r, rate=1) for r in rows[3:]], LYON, 0.05, None
    )
    assert not room._balance(Reading(NOW, 20, 22, True, 5)).sunlight
    room.history["cooling"] = room.history["cooling"][-3:]
    assert not room._balance(Reading(NOW, 20, 22, True, 5, irradiance=500)).profile


def test_evening_gain_stops_at_sunset_and_delayed_start_keeps_the_same_clock():
    room = sunny_room()
    balance = room._balance(Reading(NOW, 20, 21, True, 5, irradiance=500))
    dusk = NOW + 6 * HOUR
    sector, _ = solar.position(LYON, dusk)
    assert sector is not None
    curve = solar.forecast({sector: (0.002, 500)}, LYON, dusk, 400)
    assert 0 < curve[4] < curve[0] and curve[-1] == 0
    assert balance.sun() > 0 and not balance.later(180).sun()
    # Crossing the four-hour horizon must agree with the minute-by-minute curve.
    assert balance.coast(20, 5, 270) == pytest.approx(
        balance.projection(240, 20, 5, 5)[-1] * exp(-0.025) + 5 * (1 - exp(-0.025)),
        abs=0.0001,
    )


def test_stale_or_interrupted_windows_cannot_train_solar_gain():
    room = RoomModel(location=LYON)
    for minute in range(0, 151, 15):
        watts = None if minute == 45 else 400
        room.observe(
            Reading(START + minute * MINUTE, 20, 18, False, 5, irradiance=watts)
        )
    assert len(room.history["cooling"]) == 2
    assert [r["time"] for r in room.history["solar"]] == [START + 150 * MINUTE]
    room.interrupt()
    for minute in range(0, 91, 15):
        room.observe(
            Reading(NOW + minute * MINUTE, 20, 21, minute >= 60, 5, irradiance=500)
        )
    assert len(room.history["solar"]) == 1


def test_without_outdoor_sensor_the_reference_is_the_nighttime_drop():
    room = sunny_room([300] * 6)
    room.history["cooling"] = [dict(time=i * DAY, rate=0.4) for i in range(1, 7)]
    for row in room.history["solar"]:
        row.update(outdoor=None, rate=-0.2)
    point = Reading(NOW, 20, 19, False, irradiance=300)
    model = room._balance(point)
    assert model.sun() == pytest.approx(0.6)
    assert model.coast(20, None, 60) == pytest.approx(20.2)
    assert model.at(NOW, 0).coast(20, None, 60) == pytest.approx(19.6)


def test_sensor_requires_fresh_instantaneous_irradiance():
    now = datetime.now(UTC)

    def read(value, unit=UNIT, age=0):
        s = State(SENSOR, value, unit, last_updated=now - timedelta(minutes=age))
        return _irradiance({SENSOR: s}.get, SENSOR, now.timestamp(), False)

    assert read("410", age=15) == 410
    assert read("0") == 0
    assert read("450", age=16) is None
    assert read("450", age=-1) is None
    assert read("450", {"unit_of_measurement": "lx"}) is None
    for bad in ("nan", "inf", "-42", "1601", "unavailable", "unknown"):
        assert read(bad) is None


@pytest.mark.asyncio
async def test_configuring_sunlight_backfills_existing_room_once(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    room = dict(setup_rooms(hass)[0], rules=[], temperature_sensor="sensor.wall")
    key = room["id"]
    await manager.replace(
        0, {**manager.config, "rooms": [room], OUTDOOR: "sensor.garden"}
    )
    await hass.async_block_till_done()
    source = manager.snapshot()["analysis"][key]["sensor"]
    base = dt_util.utcnow().timestamp() - 7 * DAY

    def save(entity, value, t, attrs=None):
        hass.states.async_set(
            entity, str(value), attrs or {}, force_update=True, timestamp=t
        )

    save("sensor.garden", 5, base - 4 * MINUTE)
    save("sensor.wall", 20, base - 3 * MINUTE)
    save(
        source,
        "schedule",
        base - 2 * MINUTE,
        dict(room_id=key, manual=False, target=18, actual=18, pending=False),
    )
    save(
        room["climate"], "heat", base - MINUTE, dict(temperature=18, hvac_action="idle")
    )
    for m in range(0, 91, 15):
        save(SENSOR, 400 + m, base + m * MINUTE - 1, UNIT)
        save("sensor.wall", 20 + m / 100, base + m * MINUTE)
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    model = manager.learning.models[key]
    model.history = train().history
    saved = model.history["heating"].copy()
    await manager.replace(manager.revision, {**manager.config, SOLAR: SENSOR})
    await hass.async_block_till_done()
    await manager.learning.replay
    assert manager.learning.models[key] is model
    assert model.history["heating"] == saved
    assert not manager.learning.backfill
    (row,) = model.history["solar"]
    # The meter reports one second before each air reading. Each 15-minute
    # period ends with one second at the new level, after an 899-second ramp.
    assert row["irradiance"] == round(460 + (15 / 2) / 900, 2)
    assert row["rate"] == pytest.approx(-0.6)
    assert manager.learning.data()[key][SOLAR] == SENSOR
    await manager.learning.recalculate(key)
    assert model.history["solar"] == [row]
    await manager.replace(manager.revision, {**manager.config, SOLAR: "sensor.other"})
    await hass.async_block_till_done()
    await manager.learning.replay
    assert "solar" not in model.history
    assert model.history["heating"] == saved


def test_solar_outage_keeps_the_same_shaded_fit_in_forecasts_and_control():
    room = sunny_room()
    sun = Reading(NOW, 20, 18, False, 5, irradiance=450)
    room._balance(sun)
    fit = room._fit
    missing = Reading(NOW, 20, 18, False, 5)
    expected = 5 + 15 * exp(-0.05)
    assert room._balance(missing).coast(20, 5, 60) == pytest.approx(expected)
    assert room._balance().sun() == 0
    assert room._fit is fit
    origin = dict(at=int(NOW * 1000), air=20, target=18, outdoor=5)
    curves = replay_forecasts(
        room.history, [origin, dict(origin, irradiance=0)], 1, LYON
    )
    assert curves[0] == curves[1]
    assert curves[0][-1] == pytest.approx(expected, abs=0.0001)


@pytest.mark.parametrize("model", [RoomModel, learning._SolarReplay])
def test_irradiance_between_wall_probe_updates_is_not_ignored(model):
    room = model(location=LYON)
    # The wall probe only reports every 15 minutes. A cloud covers the
    # collector between reports, and identical reports still carry elapsed time.
    for minute in range(0, 91, 5):
        reported = START + (minute // 15 * 15) * MINUTE
        watts = 0 if minute % 15 == 5 else 600
        room.observe(
            Reading(
                START + minute * MINUTE,
                20,
                18,
                False,
                5,
                air_time=reported,
                irradiance=watts,
            )
        )
    assert room.history["solar"][0]["irradiance"] == 400


@pytest.mark.asyncio
async def test_sensor_change_during_initial_history_resumes_pending_rooms(
    climate_server, monkeypatch
):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    room = dict(setup_rooms(hass)[0], rules=[])
    await manager.replace(0, {**manager.config, "rooms": [room]})
    await hass.async_block_till_done()
    observer = manager.learning
    if observer.replay:
        await observer.replay
    started, finish = asyncio.Event(), asyncio.Event()
    calls = []

    async def read_day(func, hass, config, specs, models, states, start, end):
        calls.append(config.get(SOLAR))
        started.set()
        await finish.wait()

    monkeypatch.setattr(
        learning,
        "get_instance",
        lambda _: SimpleNamespace(async_add_executor_job=read_day),
    )
    observer.backfill[room["id"]] = "all"
    observer._seed(hass)
    original = observer.replay
    await started.wait()
    try:
        await manager.replace(manager.revision, {**manager.config, SOLAR: SENSOR})
        await hass.async_block_till_done()
    finally:
        finish.set()
    await original
    await hass.async_block_till_done()
    await observer.replay
    assert not observer.backfill
    assert calls == [None] + [SENSOR] * learning.HISTORY_DAYS


def test_solar_setup_completes_partial_night_history_without_overwriting_live_data():
    past = sunny_room()
    current = RoomModel(location=LYON)
    live = dict(
        past.history["cooling"][0], time=past.history["cooling"][0]["time"] + 60
    )
    current.history["cooling"] = [live]
    for _ in range(2):
        current.merge_solar(past, include_nights=True)
        assert current.history["cooling"][0] is live
        assert len(current.history["cooling"]) == 12
        assert len(current.history["solar"]) == 6
        assert current._balance().loss == pytest.approx(0.05)
