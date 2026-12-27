"""Upgrade a live HA entry and exercise both rule scopes with native conditions."""

import json
from copy import deepcopy
from datetime import timedelta

import pytest
from benchmark_conditions import room, setup_rooms
from homeassistant.util import dt as dt_util
from test_engine import MONDAY
from test_learning import rise

from custom_components.climate_manager.config_yaml import _parse, export_yaml
from custom_components.climate_manager.engine import Planner
from custom_components.climate_manager.formats import STORAGE
from custom_components.climate_manager.manager import Manager
from custom_components.climate_manager.validation import validate


def legacy():
    rooms = [room(i) for i in range(8)]
    for i, r in enumerate(rooms):
        r["assignments"].update(
            night="night", away="away", vacation="night" if i % 2 else None
        )
        r.update(advance=i / 2, preheat=True, prestop=True, preheat_max=2)
    rooms[0]["profiles"]["repos"] = rooms[0]["profiles"].pop("night")
    rooms[0]["assignments"].update(night="repos", away="repos")
    rooms[0].update(temperature_sensor="sensor.wall", contacts=["binary_sensor.window"])
    return {
        "version": 4,
        "revision": 43,
        "enabled": False,
        "forced": {"room_0": "repos"},
        "memory": {
            r["id"]: {"manual": True}
            if i == 1
            else {"order": {"hvac_mode": "heat", "temperature": 18}}
            for i, r in enumerate(rooms)
        },
        "config": {
            "rooms": rooms,
            "mode_entity": "input_select.mode",
            "return_entity": "input_datetime.back",
            "outdoor_temperature_sensor": "sensor.garden",
        },
    }


@pytest.mark.asyncio
async def test_upgrade_persists_once_preserving_journal_and_learning(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    old = legacy()
    setup_rooms(hass)
    hass.states.async_set("input_select.mode", "Présent")
    hass.states.async_set("binary_sensor.window", "off")
    current = STORAGE.read(old)["config"]
    await manager.ctrl.async_enable(False)
    await manager.replace(0, current)
    await hass.async_block_till_done()
    for i in range(5):
        rise(manager.learning.models["room_0"], i + 1, 45)
    history = manager.learning.data()["room_0"]["history"]
    assert len(history["heating"]) == 5
    assert await hass.config_entries.async_unload(entry.entry_id)
    path = manager.path
    backup = path.with_name(path.name + ".v4.bak")
    await hass.async_add_executor_job(path.write_text, json.dumps(old))

    for _ in range(2):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        manager = entry.runtime_data
        assert manager.config == current
        assert manager.revision == 43 and not manager.ctrl.enabled
        assert manager.ctrl.forced == old["forced"]
        assert manager.memory == old["memory"]
        assert manager.learning.data()["room_0"]["history"] == history
        stored = json.loads(await hass.async_add_executor_job(path.read_text))
        assert stored == {**old, "version": 5, "config": current}
        assert json.loads(await hass.async_add_executor_job(backup.read_text)) == old
        assert await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.asyncio
async def test_bad_journal_is_never_replaced(conditions_hass):
    hass = conditions_hass
    manager = Manager(hass, "invalid")
    data = legacy()
    data["memory"]["room_0"] = {"order": {"temperature": 18}}
    await hass.async_add_executor_job(lambda: manager.path.parent.mkdir(exist_ok=True))
    await hass.async_add_executor_job(manager.path.write_text, json.dumps(data))
    with pytest.raises(ValueError, match="Journal"):
        await manager.load()
    assert json.loads(await hass.async_add_executor_job(manager.path.read_text)) == data


def test_upgrade_only_changes_house_settings():
    data = legacy()
    before = deepcopy(data)
    converted = STORAGE.read(data)
    assert data == before
    assert STORAGE.read(converted) is converted
    config = converted["config"]
    validate(config)
    assert _parse(export_yaml(config)) == config
    assert not {"mode_entity", "return_entity"} & config.keys()
    for old, new in zip(data["config"]["rooms"], config["rooms"], strict=True):
        assert new == {**old, "assignments": {"idle": old["assignments"]["idle"]}}
    vacation, absence, night, fallback = config["common_rules"]
    assert vacation["targets"] == {f"room_{i}": "night" for i in (1, 3, 5, 7)}
    assert absence["targets"]["room_0"] == night["targets"]["room_0"] == "repos"
    assert fallback["targets"] == dict.fromkeys(absence["targets"])
    data["config"]["mode_entity"] = ""
    dormant = STORAGE.read(data)["config"]
    assert all(not rule["enabled"] for rule in dormant["common_rules"])
    assert _parse(export_yaml(dormant)) == dormant
    with pytest.raises(ValueError, match="Version"):
        _parse("version: 3\nconfig: {mode_entity: '', return_entity: '', rooms: []}")


def shared(targets, **options):
    return {
        "nom": "Télétravail",
        "conditions": [
            {"condition": "state", "entity_id": "input_boolean.work", "state": "on"}
        ],
        "targets": targets,
        **options,
    }


@pytest.mark.parametrize(
    "change",
    [
        {"targets": {}},
        {"targets": {"other": "home"}},
        {"targets": {"room_0": "missing"}},
        {"targets": {"room_0": 29}},
        {"resume": 1},
        {"required": "yes"},
        {"enabled": None},
        {"activation": -1},
        {"conditions": []},
        {"return_entity": "sensor.time"},
        {"return_entity": "input_datetime.back", "minimum": True},
        {"minimum": True, "targets": {"room_0": None}},
    ],
)
def test_bad_common_rule_rejected(change):
    with pytest.raises(ValueError, match="Règle commune 1"):
        validate(
            {
                "rooms": [room(0)],
                "common_rules": [{**shared({"room_0": "home"}), **change}],
            }
        )


@pytest.mark.asyncio
async def test_scopes_priority_and_independent_delays(conditions_hass):
    hass = conditions_hass
    rooms = [room(i) for i in range(3)]
    rooms[1]["profiles"]["zen"] = rooms[1]["profiles"].pop("night")
    rules = [
        shared({"room_0": "home", "room_1": "zen"}, activation=2, deactivation=3),
        shared({"room_0": 19, "room_1": 16}, nom="Minimum", minimum=True),
    ]
    config = {"common_rules": rules, "rooms": rooms}
    validate(config)
    planners = [Planner(config, r) for r in rooms]
    for i, p in enumerate(planners):
        await p.prepare(hass)
        hass.states.async_set(f"switch.plug_{i}", "off")
        hass.states.async_set(f"sensor.humidity_{i}", "45")
    hass.states.async_set("input_number.limit", "60")
    hass.states.async_set("input_boolean.work", "on")
    assert "input_boolean.work" not in planners[2].entities

    def at(seconds, forced=None):
        return [
            p.evaluate(MONDAY + timedelta(seconds=seconds), hass.states.get, forced)[0]
            for p in planners
        ]

    try:
        assert [s["target"] for s in at(0)] == [19, 18, 18]
        assert [s["target"] for s in at(120)] == [21, 17, 18]
        assert planners[0].explain()["common"] == [-1]
        hass.states.async_set("sensor.humidity_1", "70")
        local = at(121)[1]
        assert (local["source"], local["rule"], local["target"]) == (
            "rule",
            "Séchage",
            19,
        )
        assert planners[1].explain()["base"] == ("common", 17)
        assert at(122, "idle")[1]["source"] == "forced"
        hass.states.async_set("input_boolean.work", "unavailable")
        assert at(125)[0]["target"] == 21
        assert at(305)[0]["target"] == 18
        assert at(306)[1]["target"] == 19
    finally:
        for p in planners:
            p.conditions.close()


@pytest.mark.asyncio
async def test_no_silent_fallback_or_early_heat_on_migrated_unknown_state(
    conditions_hass,
):
    hass = conditions_hass
    config = STORAGE.read(legacy())["config"]
    r = config["rooms"][1]
    r.update(rules=[], delay=0, contacts=["binary_sensor.window"])
    r["plans"][0]["week"][0] = [{"start": 420, "end": 480, "target": "home"}]
    p = Planner(config, r)
    await p.prepare(hass)
    hass.states.async_set("binary_sensor.window", "off")
    at = MONDAY - timedelta(minutes=10)

    def evaluate():
        return p.evaluate(at, hass.states.get, predict=lambda *_: {"state": "ready"})[0]

    try:
        for mode, source in [
            ("Présent", "preheat"),
            ("Nuit", "night"),
            ("Absent", "away"),
            ("Invités", "schedule"),
        ]:
            hass.states.async_set("input_select.mode", mode)
            assert evaluate()["source"] == source
        hass.states.async_set("input_select.mode", "unavailable")
        assert evaluate()["source"] == "pending" and evaluate()["command"] is None
        hass.states.async_set(
            "binary_sensor.window", "on", timestamp=at.timestamp() - 60
        )
        assert evaluate()["source"] == "window"
    finally:
        p.conditions.close()


@pytest.mark.asyncio
async def test_resume_only_for_opted_in_rules_and_valid_changes(
    climate_server, monkeypatch
):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    hass.states.async_set("input_boolean.work", "off")
    now = dt_util.now()
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    await manager.replace(
        0,
        {
            "rooms": rooms,
            "common_rules": [
                shared({"room_0": "home"}, resume=True),
                shared({"room_1": "home"}),
            ],
        },
    )
    for r in rooms:
        await manager.ctrl.async_mode(r["id"], True)

    async def set_work(state):
        hass.states.async_set("input_boolean.work", state)
        await hass.async_block_till_done()

    await set_work("on")
    await set_work("unavailable")
    await set_work("off")
    now += timedelta(minutes=2)
    await manager.ctrl.async_recalculate()
    assert all(s["manual"] for s in manager.ctrl.status.values())
    await set_work("on")
    now += timedelta(seconds=60)
    await manager.ctrl.async_recalculate()
    assert not manager.ctrl.status["room_0"]["manual"]
    assert manager.ctrl.status["room_1"]["manual"]


@pytest.mark.asyncio
async def test_humidity_cannot_resume_manual_by_masking_presence(
    climate_server, monkeypatch
):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    r["rules"] = []
    hass.states.async_set("input_boolean.work", "on")
    now = dt_util.now()
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    humidity = shared(
        {"room_0": 19},
        nom="Séchage",
        conditions=[
            {
                "condition": "numeric_state",
                "entity_id": "sensor.humidity_0",
                "above": 60,
            }
        ],
    )
    await manager.replace(
        0,
        {
            "rooms": [r],
            "common_rules": [humidity, shared({"room_0": "home"}, resume=True)],
        },
    )
    await manager.ctrl.async_mode("room_0", True)
    for value in ("65", "55"):
        hass.states.async_set("sensor.humidity_0", value)
        await hass.async_block_till_done()
        now += timedelta(minutes=2)
        await manager.ctrl.async_recalculate()
        assert manager.ctrl.status["room_0"]["manual"]


@pytest.mark.asyncio
async def test_another_room_edit_preserves_pending_delay(climate_server, monkeypatch):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    for r in rooms:
        r["rules"] = []
    hass.states.async_set("input_boolean.work", "on")
    now = dt_util.now()
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    rule = shared({"room_0": "home", "room_1": "home"}, activation=5)
    config = {"rooms": rooms, "common_rules": [rule]}
    await manager.replace(0, config)
    old = manager.ctrl.planners["room_0"]
    now += timedelta(minutes=4)
    changed = deepcopy(config)
    changed["common_rules"][0]["targets"]["room_1"] = "idle"
    await manager.replace(1, changed)
    assert old.definition == manager.ctrl.planners["room_0"].definition
    now += timedelta(minutes=1)
    await manager.ctrl.async_recalculate()
    assert manager.ctrl.status["room_0"]["source"] == "common"
    assert manager.ctrl.status["room_1"]["source"] == "schedule"


@pytest.mark.asyncio
async def test_edit_return_date_does_not_resume_manual(climate_server, monkeypatch):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    r = setup_rooms(hass)[1]
    r["rules"] = []
    r["assignments"].update(night="night", away="away", vacation="night")
    r["profiles"]["away"]["temperature"] = 18
    hass.states.async_set("input_select.mode", "Absent")
    data = legacy()
    data["config"]["rooms"] = [r]
    now = dt_util.now()
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    await manager.replace(0, STORAGE.read(data)["config"])
    await manager.ctrl.async_mode("room_1", True)
    for when in (now + timedelta(days=1), now - timedelta(days=1)):
        hass.states.async_set(
            "input_datetime.back",
            str(when),
            {"timestamp": when.timestamp(), "has_date": True, "has_time": True},
        )
        await hass.async_block_till_done()
        now += timedelta(seconds=61)
        await manager.ctrl.async_recalculate()
        assert manager.ctrl.status["room_1"]["manual"]
