"""Returns use the arrival slot even while the house still reports Absent."""

from copy import deepcopy
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from benchmark_conditions import room, setup_rooms
from homeassistant.util import dt as dt_util
from test_engine import MONDAY, mode_config, slot
from test_learning import rise

from custom_components.climate_manager.config_yaml import export_yaml, preview
from custom_components.climate_manager.engine import Planner
from custom_components.climate_manager.preheat import Comfort
from custom_components.climate_manager.thermal import DAY, HORIZON
from custom_components.climate_manager.validation import validate

ENTITY = "input_datetime.retour"
MODE = "input_select.mode"


def settings(advance=120):
    r = room(0)
    r["rules"] = []
    r["plans"][0]["week"][0] = [slot(0, 420, "night"), slot(), slot(480, 1440, "idle")]
    config = mode_config(r)
    config["vacation"] = {
        "conditions": [{"condition": "state", "entity_id": MODE, "state": "Absent"}],
        "targets": {r["id"]: 15},
        "return_entity": ENTITY,
        "advance": advance,
    }
    return config


def set_return(hass, due, **attrs):
    hass.states.async_set(
        ENTITY,
        due.isoformat(),
        {
            "has_date": True,
            "has_time": True,
            "timestamp": due.timestamp(),
            **attrs,
        },
    )


async def prepare(hass, config, due=MONDAY):
    validate(config)
    hass.states.async_set(MODE, "Absent")
    set_return(hass, due)
    p = Planner(config, config["rooms"][0])
    await p.prepare(hass)
    return p


@pytest.mark.asyncio
async def test_fixed_return_follows_arrival_slot_then_live_schedule(conditions_hass):
    hass = conditions_hass
    config = settings()
    p = await prepare(hass, config)

    def at(seconds):
        return p.evaluate(MONDAY + timedelta(seconds=seconds), hass.states.get)

    try:
        s, _, wake = at(-7201)
        assert s["source"] == "vacation" and s["target"] == 15
        assert wake == MONDAY.timestamp() - 7200
        s, slot_now, _ = at(-7200)
        assert (s["target"], s["rule"], slot_now) == (21, "Retour de vacances", "night")
        assert p.explain()["common"] == []
        assert p.auto_target == 15
        assert at(-1)[0]["target"] == 21
        assert at(0)[0]["source"] == "schedule"
        assert p.auto_target == 21
        assert at(3600)[0]["target"] == 18
        assert at(14399)[0]["target"] == 18
        assert at(14400)[0]["source"] == "away"
        assert at(14401)[0]["target"] == 16
    finally:
        p.conditions.close()


@pytest.mark.asyncio
async def test_automatic_return_uses_variant_and_latches_until_midnight(
    conditions_hass,
):
    hass = conditions_hass
    config = settings("auto")
    r = config["rooms"][0]
    variant = deepcopy(r["plans"][0])
    variant.update(
        name="Spécial",
        conditions=[
            {"condition": "state", "entity_id": "input_boolean.special", "state": "on"}
        ],
    )
    variant["week"][0] = [slot(0, 60, 20.5)]
    r["plans"].append(variant)
    hass.states.async_set("input_boolean.special", "on")
    due = MONDAY.replace(hour=0)
    p = await prepare(hass, config, due)
    log = Comfort()
    minutes = None

    def predict(room, stamp, end, target, limit):
        assert (target, end, limit) == (20.5, due.timestamp(), HORIZON)
        return log.plan(stamp, end, target, limit, lambda: minutes)

    def at(seconds):
        return p.evaluate(
            due - timedelta(seconds=seconds), hass.states.get, predict=predict
        )

    try:
        assert "preheat" not in at(HORIZON + 1)[0]
        assert at(HORIZON)[0]["preheat"]["state"] == "unavailable"
        minutes = 0
        assert at(3600)[0]["source"] == "vacation"
        minutes = 45.5
        s, _, wake = at(2731)
        assert s["target"] == 15 and wake == due.timestamp() - 2730
        s, slot_now, _ = at(2730)
        assert (s["target"], s["source"], slot_now) == (20.5, "preheat", "idle")
        minutes = 1
        assert at(2700)[0]["target"] == 20.5
        assert at(0)[0]["target"] == 20.5
        assert at(-3600)[0]["source"] == "gap"
    finally:
        p.conditions.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("advance", ["auto", 120])
async def test_no_arrival_slot_and_stale_dates(conditions_hass, advance):
    hass = conditions_hass
    config = settings(advance)
    config["rooms"][0]["plans"][0]["week"][0] = [slot(0, 420, "night")]
    config["vacation"]["conditions"] = []
    p = await prepare(hass, config)

    def at(minutes):
        return p.evaluate(MONDAY + timedelta(minutes=minutes), hass.states.get)[0]

    try:
        assert at(1)["source"] == "away"
        set_return(hass, MONDAY, has_date=False)
        assert at(-10)["source"] == "away"
        set_return(hass, MONDAY, has_time=False)
        assert at(-10)["source"] == "away"
        hass.states.async_set(ENTITY, "unavailable")
        assert at(-10)["source"] == "away"
        set_return(hass, MONDAY)
        assert at(-180)["target"] == 15
        assert at(-10)["target"] == 15
        assert at(0)["command"] is None
        assert at(240)["target"] == 16
    finally:
        p.conditions.close()


@pytest.mark.asyncio
async def test_local_protections_and_changed_return(conditions_hass):
    hass = conditions_hass
    config = settings()
    r = config["rooms"][0]
    r.update(contacts=["binary_sensor.window"], delay=0, rules=[room(0)["rules"][0]])
    hass.states.async_set("binary_sensor.window", "off")
    hass.states.async_set("switch.plug_0", "off")
    today = dt_util.now()
    due = (today + timedelta(days=14 - today.weekday())).replace(hour=7, minute=0)
    p = await prepare(hass, config, due)

    def now(force=None):
        return p.evaluate(due - timedelta(minutes=40), hass.states.get, forced=force)[0]

    try:
        assert now()["source"] == "return"
        assert now("idle")["target"] == 18
        hass.states.async_set("binary_sensor.window", "on")
        assert now("idle")["source"] == "window"
        hass.states.async_set("binary_sensor.window", "off")
        hass.states.async_set("switch.plug_0", "on")
        assert now()["source"] == "rule"
        hass.states.async_set("switch.plug_0", "off")
        set_return(hass, due + timedelta(hours=2))
        assert now()["source"] == "vacation"
        hass.states.async_set(MODE, "unavailable")
        assert now()["source"] == "vacation"
        hass.states.async_set(MODE, "Présent")
        assert now()["source"] == "schedule"
        hass.states.async_set(MODE, "Absent")
        assert now()["source"] == "away"
        set_return(hass, due + timedelta(minutes=10))
        assert now()["source"] == "return"
    finally:
        p.conditions.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("hour", [(2027, 3, 28), (2027, 10, 31)])
async def test_elapsed_advance_and_grace_across_clock_changes(conditions_hass, hour):
    hass = conditions_hass
    due = datetime(*hour, 3, 30, tzinfo=ZoneInfo("Europe/Paris"))
    p = await prepare(hass, settings(), due)

    def at(seconds):
        now = datetime.fromtimestamp(due.timestamp() + seconds, due.tzinfo)
        return p.evaluate(now, hass.states.get)[0]["source"]

    try:
        assert at(-7201) == "vacation"
        assert at(-7200) == "return"
        assert at(14399) == "schedule"
        assert at(14400) == "away"
    finally:
        p.conditions.close()


@pytest.mark.asyncio
async def test_yaml_settings_and_exclusions(conditions_hass):
    hass = conditions_hass
    config = settings()
    excluded = room(1)
    excluded["rules"] = []
    config["rooms"].append(excluded)
    config["common_rules"][0]["targets"]["room_1"] = "away"
    vacation = config["vacation"]
    vacation.update(
        profile_group={"profile": "Confort", "rooms": ["room_0"]},
        targets={"room_0": "home"},
    )
    assert await preview(hass, export_yaml(config)) == config
    p = Planner(config, excluded)
    await p.prepare(hass)
    try:
        assert ENTITY not in p.entities
        hass.states.async_set(MODE, "Absent")
        assert p.evaluate(MONDAY, hass.states.get)[0]["source"] == "away"
    finally:
        p.conditions.close()
    for change in (
        {"advance": True},
        {"advance": 1441},
        {"advance": -1},
        {"advance": 0.5},
        {"advance": "fixed"},
        {"return_entity": "input_datetime."},
        {"return_entity": "sensor.wall"},
        {"conditions": [{"condition": "unknown_type"}]},
        {"targets": {"room_0": "night"}},
    ):
        with pytest.raises(ValueError):
            await preview(
                hass, export_yaml({**config, "vacation": {**vacation, **change}})
            )


@pytest.mark.asyncio
async def test_trip_survives_reload_and_cannot_rearm_on_the_next_absence(
    climate_server,
):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    r["rules"] = []
    key = r["id"]
    config = mode_config(r, away="home")
    settings_now = settings()["vacation"]
    config["vacation"] = {**settings_now, "targets": {key: "night"}}
    now = dt_util.now()
    hass.states.async_set(MODE, "Absent")
    set_return(hass, now + timedelta(hours=3))
    await manager.replace(0, config)
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["source"] == "vacation"
    set_return(hass, now + timedelta(minutes=45))
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["source"] == "return"
    await manager.ctrl.async_mode(key, True)
    assert manager.ctrl.status[key]["manual"]
    hass.states.async_set(MODE, "Présent")
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    manager = entry.runtime_data
    await manager.ctrl.async_mode(key, False)
    hass.states.async_set(MODE, "Absent")
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["source"] == "away"
    set_return(hass, now + timedelta(days=1))
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["source"] == "vacation"
    await manager.replace(manager.revision, mode_config(r, away="home"))
    assert manager.ctrl.status[key]["source"] == "away"


@pytest.mark.asyncio
async def test_real_model_warms_rooms_independently(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    for r in rooms:
        r.update(rules=[], temperature_sensor="sensor.wall")
        r["profiles"]["idle"]["temperature"] = 20
    now = dt_util.now()
    hass.states.async_set("sensor.wall", "18")
    set_return(hass, now + timedelta(minutes=30))
    vacation = {
        **settings("auto")["vacation"],
        "conditions": [],
        "targets": {r["id"]: 17 for r in rooms},
    }
    orders = []

    async def record(call):
        orders.append(call.data["temperature"])

    hass.services.async_register("climate", "set_temperature", record)
    await manager.replace(0, {"rooms": rooms, "common_rules": [], "vacation": vacation})
    await hass.async_block_till_done()
    for r, duration in zip(rooms, (40, 20), strict=True):
        model = manager.learning.models[r["id"]]
        model.interrupt()
        for i in range(5):
            rise(model, int(now.timestamp() // DAY) - 6 + i, duration)
    await manager.ctrl.async_recalculate()
    await hass.async_block_till_done()
    s = manager.ctrl.status
    assert s["room_0"]["target"] == 20 and s["room_0"]["preheat"]["minutes"] == 40
    assert s["room_1"]["target"] == 17 and s["room_1"]["preheat"]["minutes"] == 20
    assert 20 in orders
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.runtime_data.ctrl.status["room_0"]["target"] == 20


@pytest.mark.asyncio
async def test_grace_restarts_on_schedule_and_ends_on_presence(conditions_hass):
    hass = conditions_hass
    config = settings(0)
    p = await prepare(hass, config)
    try:
        assert (
            p.evaluate(MONDAY - timedelta(seconds=1), hass.states.get)[0]["target"]
            == 15
        )
        saved = list(p.trip)
    finally:
        p.conditions.close()

    from custom_components.climate_manager.vacation import Trip

    p = await prepare(hass, config)
    p.trip = Trip.restore(saved)
    try:
        now = MONDAY + timedelta(minutes=10)
        assert p.evaluate(now, hass.states.get)[0]["source"] == "schedule"
        hass.states.async_set(MODE, "Présent")
        assert p.evaluate(now, hass.states.get)[0]["rule"] is None
        hass.states.async_set(MODE, "Absent")
        assert p.evaluate(now, hass.states.get)[0]["source"] == "away"
    finally:
        p.conditions.close()


@pytest.mark.asyncio
async def test_schedule_only_exception_has_no_fixed_lead(conditions_hass):
    hass = conditions_hass
    config = settings()
    config["vacation"]["targets"]["room_0"] = None
    p = await prepare(hass, config)
    try:
        assert (
            p.evaluate(MONDAY - timedelta(minutes=40), hass.states.get)[0]["target"]
            == 17
        )
        assert p.evaluate(MONDAY, hass.states.get)[0]["target"] == 21
    finally:
        p.conditions.close()
