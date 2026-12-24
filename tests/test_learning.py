"""Thermal learning against timed observations, real HA events and Recorder."""

from datetime import timedelta

import pytest
from benchmark_conditions import setup_rooms
from homeassistant.components.recorder import get_instance
from homeassistant.util import dt as dt_util
from test_integration import request

from custom_components.climate_manager.config_yaml import _parse, export_yaml
from custom_components.climate_manager.const import OUTDOOR, WATER
from custom_components.climate_manager.learning import _degrees, learning_store
from custom_components.climate_manager.thermal import (
    DAY,
    MAX_RECORDS,
    MINUTE,
    Reading,
    RoomModel,
)
from custom_components.climate_manager.validation import validate


def rise(model, day, duration=40, outdoor=4, water=39, valve=18.5):
    stamp = day * DAY

    def point(minute, air, target=20):
        model.observe(
            Reading(stamp + minute * MINUTE, air, target, None, valve, outdoor, water)
        )

    point(-1, 18, 18)
    point(0, 18)
    prediction = model.summary()["current"]
    point(10, 18.1)
    point(15, 18.4)
    point(duration, 20)
    point(duration + 5, 20.1)
    return prediction


def test_forecast_uses_only_previous_comparable_cycles():
    model = RoomModel()
    for i, duration in enumerate((38, 39, 40, 41, 42)):
        assert rise(model, i, duration) is None
    assert rise(model, 5, 24, outdoor=16) is None
    assert rise(model, 6, 25, water=60) is None
    assert rise(model, 7, 26, valve=20) is None
    prediction = rise(model, 8, 48)
    assert prediction == {"matches": 5, "minutes": 40, "baseline": 38.5}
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
    assert replay.summary()["current"] == {"matches": 6, "minutes": 35, "baseline": 35}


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
    assert stats["cooling_by_gap"][2] == {"count": 1, "rate": 0.6}
    assert stats["peaks"] == 0


def test_lower_target_at_stop_does_not_create_overshoot():
    model = RoomModel()
    model.observe(Reading(0, 20, 20, True))
    for minute, air in ((1, 20), (11, 20.2), (31, 20)):
        model.observe(Reading(minute * MINUTE, air, 17, False))
    assert model.summary()["overshoot"] is None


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
    assert stats["cooling_by_gap"][1] == {"count": 1, "rate": 0.5}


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
    await manager.replace(manager.revision, {**manager.config, WATER: ""})
    await hass.async_block_till_done()
    assert manager.ctrl is ctrl and ctrl.status[key]["pending"] and len(orders) == 1
    attrs.update(temperature=20, hvac_action="heating")
    hass.states.async_set(thermostat, "heat", attrs)
    await hass.async_block_till_done()
    assert model.rise and model.rise.start.target == 20
    assert model.rise.start.others == 1
    hass.states.async_set("sensor.wall", "unavailable")
    await hass.async_block_till_done()
    assert not model.rise and not model.previous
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
    await request(hass, "reset_learning", room_id=key, revision=manager.revision)
    assert not manager.learning.summary()[key]["count"]
    assert manager.learning.summary()["room_1"]["minutes"] == 36
    assert len(orders) == 1 and manager.ctrl.status[key]["manual"]
    assert await hass.config_entries.async_reload(entry.entry_id)
    manager = entry.runtime_data
    assert not manager.learning.summary()[key]["count"]
    assert manager.learning.summary()["room_1"]["minutes"] == 36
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
        0, {**manager.config, "rooms": rooms, OUTDOOR: "sensor.garden"}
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
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data.learning.replay is None
    assert entry.runtime_data.learning.summary()["room_0"]["count"] == 1
