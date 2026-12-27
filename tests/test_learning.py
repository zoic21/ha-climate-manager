"""Thermal learning against timed observations, real HA events and Recorder."""

import json
from datetime import timedelta
from math import ceil

import pytest
from benchmark_conditions import setup_rooms
from homeassistant.components.recorder import get_instance
from homeassistant.util import dt as dt_util
from test_integration import request

from custom_components.climate_manager.config_yaml import _parse, export_yaml
from custom_components.climate_manager.const import OUTDOOR
from custom_components.climate_manager.learning import (
    _degrees,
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


def test_partial_history_only_applies_where_the_path_is_known():
    m = RoomModel()
    for day in range(5):
        m.observe(Reading(DAY * day, 18, 20, True))
        m.observe(Reading(DAY * day + 15 * MINUTE, 18.5, 20, False))
    assert not m.summary()["ready"]
    assert m.predict(Reading(6 * DAY, 18, 20, False)) is None
    for day in range(6, 11):
        m.observe(Reading(DAY * day, 19.5, 20, True))
        m.observe(Reading(DAY * day + 15 * MINUTE, 20, 20, False))
    assert m.summary()["ready"]
    assert m.predict(Reading(12 * DAY, 19.7, 20, False)) == 9
    assert m.predict(Reading(12 * DAY, 18, 20, False)) is None


def test_new_report_required_to_time_cooling():
    m = RoomModel()
    for t, air, report in [(0, 20, 0), (30, 20, 30), (60, 19.8, 60), (90, 19.8, 60)]:
        m.observe(Reading(t * MINUTE, air, 18, False, 4, air_time=report * MINUTE))
    assert not m.summary()["rests"]
    m.observe(Reading(105 * MINUTE, 19.5, 18, False, 4))
    assert m.summary()["cooling"] == 0.4


def test_estimate_adds_durations_and_recalculates_at_each_reading():
    m = RoomModel()
    for day in range(5):
        for t, air in [(0, 18), (15, 19), (30, 19.5), (45, 19.75), (60, 20)]:
            m.observe(Reading(day * DAY + t * MINUTE, air, 20, t < 60))
        assert m.summary()["ready"] == (day == 4)
    point = Reading(6 * DAY, 18.75, 20, True)
    # 0.25/4 + 0.5/2 + 0.5/1 hours.
    assert m.predict(point) == 48.75
    m.observe(point)
    assert m.summary()["current"] == dict(
        minutes=48.75, arrival=6 * DAY + 48.75 * MINUTE, matches=5, confidence="medium"
    )
    m.observe(Reading(6 * DAY + 12 * MINUTE, 19.2, 20, True))
    assert m.summary()["current"]["minutes"] == 39
    m.observe(Reading(6 * DAY + 13 * MINUTE, 19.2, 22, True))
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
    old = {"mode_entity": "", "return_entity": "", "rooms": []}
    config = {**old, OUTDOOR: "sensor.garden"}
    assert _parse(export_yaml(old)) == old
    assert _parse(export_yaml(config)) == config
    legacy = {**config, "water_temperature_sensor": "sensor.flow"}
    assert _parse(export_yaml(legacy)) == config
    with pytest.raises(ValueError):
        validate(legacy)
    with pytest.raises(ValueError):
        validate({**old, OUTDOOR: "climate.home"})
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
@pytest.mark.parametrize("upgrade", [False, True])
async def test_seed_from_recorder_once(climate_server, upgrade):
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
    await hass.async_block_till_done()
    await get_instance(hass).async_block_till_done()
    assert await hass.config_entries.async_unload(entry.entry_id)
    store = learning_store(hass, entry.entry_id)
    if upgrade:

        def add_legacy_setting():
            state = json.loads(manager.path.read_text())
            state["config"]["water_temperature_sensor"] = "sensor.flow"
            manager.path.write_text(json.dumps(state))

        await hass.async_add_executor_job(add_legacy_setting)
        history = {
            "cycles": [{"water_mean": 41}],
            "cooling": [{"time": base, "air": 20, "outdoor": 4, "rate": 0.2}],
            "peaks": [{"time": base, "lag": 15, "gain": 0.3}],
        }
        await store.async_save(
            {"room_0": {"identity": [climate, "sensor.wall", []], "history": history}}
        )
    else:
        await store.async_remove()
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert "water_temperature_sensor" not in entry.runtime_data.config
    observer = entry.runtime_data.learning
    assert observer.replay
    await observer.replay
    stats = observer.summary()["room_0"]
    assert stats["count"] == 1 and stats["speed"] > 0 and stats["heating"]
    assert stats["peaks"] == stats["rests"] == int(upgrade)
    assert "water" not in json.dumps(observer.data())
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data.learning.replay is None
    assert entry.runtime_data.learning.summary()["room_0"]["count"] == 1
