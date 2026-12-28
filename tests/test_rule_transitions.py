"""Cross-check rule priority, manual overrides and empty schedule transitions."""

import json
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest
from benchmark_conditions import room, setup_rooms
from homeassistant.util import dt as dt_util
from test_engine import MONDAY

from custom_components.climate_manager.engine import Planner
from custom_components.climate_manager.validation import validate

pytestmark = pytest.mark.asyncio


@asynccontextmanager
async def prepare(hass, r, common=None):
    config = {"rooms": [r], "common_rules": common or []}
    validate(config)
    planner = Planner(config, r)
    await planner.prepare(hass)
    try:
        yield planner
    finally:
        planner.conditions.close()


def state(entity, value="on", **extra):
    return {"condition": "state", "entity_id": entity, "state": value, **extra}


def log_orders(hass):
    orders = []

    async def record(call):
        orders.append(call.data["temperature"])

    hass.services.async_register("climate", "set_temperature", record)
    return orders


@pytest.mark.parametrize("reload_during_gap", [False, True])
async def test_late_echo_after_a_short_gap(
    climate_server, monkeypatch, reload_during_gap
):
    """A delayed reply within 120 s is not a manual adjustment."""
    hass, entry, _ = climate_server
    now = dt_util.now().replace(microsecond=0) + timedelta(days=1)
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    r = setup_rooms(hass)[0]
    key = r["id"]
    r["plans"][0]["week"] = [[] for _ in range(7)]
    r["rules"][1].update(conditions=[state("input_boolean.dry")], minimum=False)
    hass.states.async_set("input_boolean.dry", "off")
    hass.states.async_set("switch.plug_0", "on")
    orders = log_orders(hass)
    await entry.runtime_data.replace(0, {"rooms": [r], "common_rules": []})
    ctrl = entry.runtime_data.ctrl
    await hass.async_block_till_done()
    assert orders == [21]
    now += timedelta(seconds=10)
    hass.states.async_set("switch.plug_0", "off")
    await hass.async_block_till_done()
    assert ctrl.status[key]["source"] == "gap" and orders == [21]
    if reload_during_gap:
        assert await hass.config_entries.async_reload(entry.entry_id)
        ctrl = entry.runtime_data.ctrl
        await hass.async_block_till_done()
        assert ctrl.status[key]["source"] == "gap" and orders == [21]
    now += timedelta(seconds=10)
    hass.states.async_set("input_boolean.dry", "on")
    await hass.async_block_till_done()
    assert orders == [21, 19]
    now += timedelta(seconds=5)
    attrs = dict(hass.states.get(r["climate"]).attributes, temperature=21)
    hass.states.async_set(r["climate"], "heat", attrs)
    await hass.async_block_till_done()
    assert not ctrl.status[key]["manual"]
    now += timedelta(seconds=25)
    await ctrl.async_recalculate()
    await hass.async_block_till_done()
    assert orders == [21, 19, 19]


@pytest.mark.parametrize("scope", ["common", "local"])
async def test_lower_unavailable_rule_waits_for_min_duration(
    climate_server, monkeypatch, scope
):
    """A lower unavailable rule may only block the target after the hold."""
    hass, entry, _ = climate_server
    now = dt_util.now().replace(microsecond=0) + timedelta(days=1)
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    r = setup_rooms(hass)[0]
    hass.states.async_set("input_boolean.holiday", "on")
    hass.states.async_set("input_boolean.absence", "unavailable")
    rules = [
        dict(
            nom="Vacances", conditions=[state("input_boolean.holiday")], min_duration=5
        ),
        dict(nom="Absence", conditions=[state("input_boolean.absence")], required=True),
    ]
    for rule, value in zip(rules, (16, 18), strict=True):
        if scope == "common":
            rule["targets"] = {r["id"]: value}
        else:
            rule["temperature"] = value
    r["rules"] = rules if scope == "local" else []
    orders = log_orders(hass)
    await entry.runtime_data.replace(
        0, {"rooms": [r], "common_rules": rules if scope == "common" else []}
    )
    ctrl = entry.runtime_data.ctrl
    await hass.async_block_till_done()
    assert orders == [16]
    # Confirm the target before advancing past the valve's retry interval.
    valve = r["climate"]
    attrs = dict(hass.states.get(valve).attributes, temperature=16)
    hass.states.async_set(valve, "heat", attrs)
    await hass.async_block_till_done()
    assert not ctrl.status[r["id"]]["pending"]
    now += timedelta(minutes=1)
    hass.states.async_set("input_boolean.holiday", "off")
    await hass.async_block_till_done()
    trace = "common" if scope == "common" else "rules"
    assert ctrl.analysis[r["id"]][trace] == [-5]
    assert ctrl.status[r["id"]]["target"] == 16
    now += timedelta(minutes=4)
    await ctrl.async_recalculate()
    await hass.async_block_till_done()
    assert ctrl.analysis[r["id"]][trace] == [0, -2]
    assert ctrl.status[r["id"]]["error"]
    assert orders == [16]


@pytest.mark.parametrize("test_profile", [None, "first", "last"])
async def test_explicit_free_interval_in_or(conditions_hass, test_profile):
    """A free interval matches the explicit off branch regardless of order."""
    r = room(0)
    r["plans"][0]["week"] = [[] for _ in range(7)]
    choices = [state("schedule.internal", "off")]
    if test_profile:
        choices.insert(
            0 if test_profile == "first" else 1,
            state("schedule.internal", "idle", attribute="target"),
        )
    r["rules"] = [
        dict(
            nom="Libre ou Éco",
            temperature=19,
            conditions=[dict(condition="or", conditions=choices)],
        )
    ]
    async with prepare(conditions_hass, r) as planner:
        decision, _, _ = planner.evaluate(MONDAY, conditions_hass.states.get)
        assert decision["target"] == 19


async def test_missing_profile_in_or_cannot_match_by_negation(conditions_hass):
    r = room(0)
    r["plans"][0]["week"] = [[] for _ in range(7)]
    profile = state("schedule.internal", "idle", attribute="target")
    choices = [dict(condition="not", conditions=[profile]), state("schedule.internal")]
    r["rules"] = [
        dict(
            nom="Autre profil",
            temperature=22,
            required=True,
            conditions=[dict(condition="or", conditions=choices)],
        ),
        dict(
            nom="Libre", temperature=19, conditions=[state("schedule.internal", "off")]
        ),
    ]
    async with prepare(conditions_hass, r) as planner:
        decision, _, _ = planner.evaluate(MONDAY, conditions_hass.states.get)
        assert not decision["error"] and decision["target"] == 19
        assert planner.explain()["rules"] == [-3, -1]


async def test_variant_with_a_free_interval_and_external_condition(conditions_hass):
    hass = conditions_hass
    r = room(0)
    r["rules"] = []
    standard = r["plans"][0]
    standard["week"][0] = []
    profile = state("schedule.internal", "idle", attribute="target")
    free = state("schedule.internal", "off")
    choices = dict(condition="or", conditions=[profile, free])
    r["plans"].append(
        dict(
            name="Travail",
            week=[[dict(start=0, end=1440, target="home")]] * 7,
            conditions=[
                dict(condition="and", conditions=[choices, state("input_boolean.work")])
            ],
        )
    )
    async with prepare(hass, r) as planner:
        for value, expected in (
            ("on", 21),
            ("unavailable", None),
            ("off", None),
            ("on", 21),
        ):
            hass.states.async_set("input_boolean.work", value)
            decision, _, _ = planner.evaluate(MONDAY, hass.states.get)
            assert decision["target"] == expected


@pytest.mark.parametrize("scope", ["local", "common", "both"])
async def test_minimum_alone_never_reduces_the_valve_setting(conditions_hass, scope):
    hass = conditions_hass
    r = room(0)
    r["plans"][0]["week"][0] = [dict(start=480, end=540, target="idle")]
    hass.states.async_set("input_boolean.dry", "on")
    floor = dict(nom="Séchage", conditions=[state("input_boolean.dry")], minimum=True)
    r["rules"] = [dict(floor, temperature=19)] if scope != "common" else []
    common = (
        [dict(floor, targets={r["id"]: 18 if scope == "both" else 19})]
        if scope != "local"
        else []
    )
    async with prepare(hass, r, common) as planner:

        def evaluate(reported, hour=7, forced=None):
            hass.states.async_set(r["climate"], "heat", {"temperature": reported})
            return planner.evaluate(MONDAY.replace(hour=hour), hass.states.get, forced)[
                0
            ]

        above = evaluate(21)
        assert above["source"] == "gap" and above["command"] is None
        assert evaluate(17)["target"] == 19
        assert evaluate(21, hour=8)["target"] == 19
        assert evaluate(21, forced="night")["target"] == 17


@pytest.mark.parametrize("scope", ["common", "local"])
async def test_min_duration_and_higher_priority(conditions_hass, scope):
    """Only live selections start a hold. A higher priority rule can replace it."""
    hass = conditions_hass
    r = room(0)
    rules = [
        dict(nom="Prioritaire", conditions=[state("input_boolean.priority")]),
        dict(nom="Séchage", conditions=[state("input_boolean.dry")], min_duration=10),
    ]
    for rule, value in zip(rules, (21, 19), strict=True):
        if scope == "common":
            rule["targets"] = {r["id"]: value}
        else:
            rule["temperature"] = value
    r["rules"] = rules if scope == "local" else []
    async with prepare(hass, r, rules if scope == "common" else []) as planner:
        group = planner.local if scope == "local" else planner.common

        def at(minute):
            return planner.evaluate(
                MONDAY + timedelta(minutes=minute), hass.states.get
            )[0]["target"]

        hass.states.async_set("input_boolean.priority", "off")
        hass.states.async_set("input_boolean.dry", "on")
        selected, blocked = group.select(hass.states.get, "idle", MONDAY.timestamp())
        assert selected["nom"] == "Séchage" and not blocked
        assert group.hold is None
        assert at(0) == 19
        hass.states.async_set("input_boolean.dry", "off")
        assert at(2) == 19
        hass.states.async_set("input_boolean.priority", "on")
        assert (
            group.select(hass.states.get, "idle", MONDAY.timestamp())[0]["nom"]
            == "Prioritaire"
        )
        assert group.hold is not None
        assert at(3) == 21
        hass.states.async_set("input_boolean.priority", "off")
        assert at(4) == 18
        hass.states.async_set("input_boolean.dry", "on")
        assert at(5) == 19
        hass.states.async_set("input_boolean.dry", "off")
        assert at(14) == 19
        assert at(15) == 18


async def test_restart_with_multiple_cancelled_orders(climate_server, monkeypatch):
    hass, entry, _ = climate_server
    now = dt_util.now().replace(microsecond=0) + timedelta(days=1)
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    r = dict(setup_rooms(hass)[0], rules=[])
    orders = log_orders(hass)
    manager = entry.runtime_data
    await manager.replace(0, {"rooms": [r], "common_rules": []})
    for target in (19, 20, 21):
        await manager.set_temperature(r["id"], "idle", target)
        now += timedelta(seconds=10)
    await hass.async_block_till_done()
    raw = json.loads(await hass.async_add_executor_job(manager.path.read_text))
    record = raw["memory"][r["id"]]
    assert set(record) == {
        "echo",
        "until",
        "order",
        "previous",
        "before",
        "sent",
        "step",
    }
    assert record["echo"]["temperature"] == 20
    assert raw["older_echoes"][r["id"]][0]["echo"]["temperature"] == 19
    assert orders == [19, 20, 21]
    assert await hass.config_entries.async_reload(entry.entry_id)
    ctrl = entry.runtime_data.ctrl
    hass.states.async_set(
        r["climate"],
        "heat",
        dict(hass.states.get(r["climate"]).attributes, temperature=19),
    )
    await hass.async_block_till_done()
    assert not ctrl.status[r["id"]]["manual"] and orders == [19, 20, 21]
