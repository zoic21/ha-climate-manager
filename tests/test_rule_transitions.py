"""Cross-check rule priority, manual overrides and empty schedule transitions."""

from contextlib import asynccontextmanager
from datetime import timedelta

import pytest
from benchmark_conditions import room, setup_rooms
from homeassistant.util import dt as dt_util
from test_engine import MONDAY
from test_learning import rise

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


def vacation(hass, room_id, back):
    hass.states.async_set("input_boolean.holiday", "on")
    hass.states.async_set(
        "input_datetime.back",
        str(back),
        {"timestamp": back.timestamp(), "has_date": True, "has_time": True},
    )
    return {
        "nom": "Vacances",
        "conditions": [state("input_boolean.holiday")],
        "targets": {room_id: 16},
        "return_entity": "input_datetime.back",
    }


async def test_manual_survives_unused_fixed_lead(climate_server, monkeypatch):
    """An unused fixed advance must not end a manual adjustment."""
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    now = dt_util.now().replace(microsecond=0) + timedelta(seconds=30)
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    r = setup_rooms(hass)[0]
    key = r["id"]
    r.update(advance=2, preheat=True, rules=[])
    back = now + timedelta(minutes=121)
    orders = log_orders(hass)

    def report(temp):
        attrs = dict(hass.states.get(r["climate"]).attributes)
        attrs.update(temperature=temp, current_temperature=17, hvac_action="idle")
        hass.states.async_set(r["climate"], "heat", attrs)

    report(16)
    await manager.replace(
        0, {"rooms": [r], "common_rules": [vacation(hass, key, back)]}
    )
    await hass.async_block_till_done()
    await manager.ctrl.async_mode(key, True)
    report(20)
    await hass.async_block_till_done()
    # Five heating cycles at 2 °C/h predict 30 min to go from 17 to 18 °C.
    for i in range(5):
        rise(manager.learning.models[key], int(now.timestamp() // 86400) - 6 + i, 60)
    assert manager.ctrl.status[key]["manual"] and not orders
    now += timedelta(minutes=1)
    await manager.ctrl.async_recalculate()
    await hass.async_block_till_done()
    status = manager.ctrl.status[key]
    assert (status["manual"], orders) == (True, [])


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
async def test_lower_unavailable_rule_does_not_restart_higher_timer(
    climate_server, monkeypatch, scope
):
    """Both scopes preserve timers above an unavailable rule."""
    hass, entry, _ = climate_server
    now = dt_util.now().replace(microsecond=0) + timedelta(days=1)
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    r = setup_rooms(hass)[0]
    hass.states.async_set("input_boolean.holiday", "on")
    hass.states.async_set("input_boolean.absence", "unavailable")
    rules = [
        dict(nom="Vacances", conditions=[state("input_boolean.holiday")], activation=5),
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
    assert not orders and ctrl.status[r["id"]]["error"]
    trace = ctrl.analysis[r["id"]]
    assert trace["common" if scope == "common" else "rules"] == [-4, -2]
    now += timedelta(minutes=5)
    await ctrl.async_recalculate()
    await hass.async_block_till_done()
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


@pytest.mark.parametrize("preheat", [False, True])
async def test_return_without_arrival_slot_preserves_fixed_fallback(
    conditions_hass, preheat
):
    """Without an arrival target the fixed advance releases the schedule."""
    hass = conditions_hass
    r = room(0)
    r.update(advance=2, preheat=preheat, rules=[])
    r["plans"][0]["week"][0] = [dict(start=420, end=480, target="home")]
    back = MONDAY + timedelta(hours=2)
    async with prepare(hass, r, [vacation(hass, r["id"], back)]) as planner:
        results = []
        for hour in (7, 8):
            decision, _, _ = planner.evaluate(
                MONDAY.replace(hour=hour),
                hass.states.get,
                predict=lambda *_: {"state": "unavailable"},
            )
            results.append((decision["target"], decision["command"] is not None))
        assert results == [(21, True), (None, False)]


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
