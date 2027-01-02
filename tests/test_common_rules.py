"""Upgrade a live HA entry and exercise both rule scopes with native conditions."""

import json
from copy import deepcopy
from datetime import timedelta

import pytest
from benchmark_conditions import room, setup_rooms
from homeassistant.util import dt as dt_util
from test_engine import MONDAY, mode_config
from test_learning import rise

from custom_components.climate_manager.config_yaml import _parse, export_yaml
from custom_components.climate_manager.engine import Planner
from custom_components.climate_manager.formats import read_storage, upgrade_config
from custom_components.climate_manager.manager import Manager
from custom_components.climate_manager.validation import validate


@pytest.mark.parametrize("version", [None, True, 4, 5.0, "5", 10])
def test_reject_unsupported_storage(version):
    with pytest.raises(ValueError, match="Version"):
        read_storage({"version": version})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "record",
    [
        {"order": {"hvac_mode": "heat"}},
        {"echoes": []},
        {"echoes": [{"echo": {"hvac_mode": "off"}, "until": 20}] * 2},
        {
            "echoes": [
                {"echo": {"hvac_mode": "off"}, "until": 20},
                {"echo": {"hvac_mode": "heat", "temperature": 17}, "until": True},
            ]
        },
        {
            "echoes": [
                {"echo": {"hvac_mode": "off"}, "until": 20},
                {
                    "echo": {"hvac_mode": "heat", "temperature": 17},
                    "until": 30,
                    "extra": 1,
                },
            ]
        },
    ],
)
async def test_bad_journal_is_never_replaced(conditions_hass, record):
    hass = conditions_hass
    manager = Manager(hass, "invalid")
    data = {
        "version": 5,
        "revision": 43,
        "enabled": False,
        "forced": {},
        "config": mode_config(room(0)),
        "memory": {"room_0": record},
    }
    await hass.async_add_executor_job(lambda: manager.path.parent.mkdir(exist_ok=True))
    await hass.async_add_executor_job(manager.path.write_text, json.dumps(data))
    with pytest.raises(ValueError, match="Journal"):
        await manager.load()
    assert json.loads(await hass.async_add_executor_job(manager.path.read_text)) == data
    assert not manager.path.with_name(manager.path.name + ".v5.bak").exists()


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
        {"resume": True},
        {"profile_group": None},
        {"profile_group": {"profile": "Confort", "rooms": ["room_0", "room_0"]}},
        {"profile_group": {"profile": "Confort", "rooms": ["unknown"]}},
        {"profile_group": {"profile": "Nuit", "rooms": ["room_0"]}},
        {"profile_group": {"profile": None, "rooms": ["room_0"]}},
        {"profile_group": {"profile": "Inconnu", "rooms": ["room_0"]}},
        {"profile_group": {"profile": "Confort", "rooms": ["room_0"]}, "targets": {}},
        {"required": "yes"},
        {"enabled": None},
        {"activation": 1},
        {"deactivation": 1},
        {"min_duration": -1},
        {"min_duration": True},
        {"conditions": []},
        {"return_entity": "sensor.time"},
        {"return_entity": "input_datetime.back"},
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
async def test_missing_common_profile_skips_rule_and_its_conditions(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:4]
    for r in rooms:
        r["rules"] = []
    for r in rooms[1:3]:
        del r["profiles"]["home"]
    hass.states.async_set("input_boolean.work", "on")
    group = {"profile": "CONFORT", "rooms": ["room_0", "room_1", "room_2"]}
    rule = shared({"room_0": "home"}, profile_group=group, required=True)
    other = shared({"room_1": 19}, nom="Suivante")
    other["conditions"][0]["entity_id"] = "input_boolean.next"
    hass.states.async_set("input_boolean.next", "on")
    config = {"common_rules": [rule, other], "rooms": rooms}
    assert _parse(export_yaml(config)) == config
    await manager.replace(0, config)
    assert await hass.config_entries.async_reload(entry.entry_id)
    ctrl = entry.runtime_data.ctrl
    # The fourth room has the profile but was added after the selection.
    assert [ctrl.status[r["id"]]["target"] for r in rooms] == [21, 19, 18, 18]
    hass.states.async_set("input_boolean.work", "unavailable")
    await hass.async_block_till_done()
    for r in rooms[1:]:
        assert "input_boolean.work" not in ctrl.planners[r["id"]].entities
        assert ctrl.status[r["id"]]["error"] is None
    assert ctrl.status["room_1"]["target"] == 19
    assert ctrl.status["room_2"]["source"] == "schedule"


def test_profile_group_with_no_match_is_inert():
    r = room(0)
    group = {"profile": "Invités", "rooms": [r["id"]]}
    rule = shared({}, profile_group=group)
    config = {"rooms": [r], "common_rules": [rule]}
    assert _parse(export_yaml(config)) == config
    assert not Planner(config, r).shared
    rule.update(targets={r["id"]: None}, profile_group={**group, "profile": None})
    validate(config)
    assert Planner(config, r).shared[0]["target"] is None


@pytest.mark.asyncio
async def test_disabled_rules_skip_subscriptions_and_survive_restart(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    key = r["id"]
    r["rules"][0].update(enabled=False, required=True, min_duration=1)
    hass.states.async_set("switch.plug_0", "unavailable")
    hass.states.async_set("sensor.humidity_0", "70")
    disabled = shared({key: "away"}, required=True, enabled=False)
    config = {"rooms": [r], "common_rules": [disabled]}
    assert _parse(export_yaml(config)) == config
    await manager.replace(0, config)
    assert await hass.config_entries.async_reload(entry.entry_id)
    manager = entry.runtime_data
    assert manager.config == config
    p = manager.ctrl.planners[key]
    assert p.entities.isdisjoint({"switch.plug_0", "input_boolean.work"})
    assert p.local.hold is None
    assert p.explain()["rules"] == [-1] and p.explain()["common"] == []
    assert manager.ctrl.status[key]["rule"] == "Séchage"
    restored = deepcopy(manager.config)
    restored["rooms"][0]["rules"][0]["enabled"] = True
    await manager.replace(manager.revision, restored)
    assert "switch.plug_0" in manager.ctrl.planners[key].entities
    assert manager.ctrl.status[key]["error"]
    assert manager.ctrl.status[key]["command"] is None


@pytest.mark.asyncio
async def test_editing_disabled_rule_preserves_min_duration(
    climate_server, monkeypatch
):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    r["rules"][0]["enabled"] = False
    r["rules"][1]["min_duration"] = 5
    now = dt_util.now()
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    await manager.replace(0, {"rooms": [r], "common_rules": []})
    assert manager.ctrl.analysis[r["id"]]["rules"] == [-1]
    now += timedelta(minutes=4)
    hass.states.async_set("sensor.humidity_0", "50")
    await hass.async_block_till_done()
    edited = deepcopy(manager.config)
    edited["rooms"][0]["rules"][0]["nom"] = "Prise du bureau"
    await manager.replace(1, edited)
    assert manager.ctrl.status[r["id"]]["rule"] == "Séchage"
    now += timedelta(minutes=1)
    await manager.ctrl.async_recalculate()
    assert manager.ctrl.status[r["id"]]["source"] == "schedule"


@pytest.mark.asyncio
async def test_scopes_priority_and_independent_holds(conditions_hass):
    hass = conditions_hass
    rooms = [room(i) for i in range(3)]
    rooms[1]["profiles"]["zen"] = rooms[1]["profiles"].pop("night")
    rules = [
        shared({"room_0": "home", "room_1": "zen"}, min_duration=3),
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
        assert [s["target"] for s in at(0)] == [21, 17, 18]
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
        assert at(180)[0]["target"] == 18
        assert at(306)[1]["target"] == 19
    finally:
        for p in planners:
            p.conditions.close()


@pytest.mark.asyncio
async def test_no_silent_fallback_or_early_heat_on_unknown_state(
    conditions_hass,
):
    hass = conditions_hass
    r = room(1)
    r.update(preheat=True, rules=[], delay=0, contacts=["binary_sensor.window"])
    config = mode_config(r)
    r["plans"][0]["week"][0] = [
        {"start": 0, "end": 420, "target": "idle"},
        {"start": 420, "end": 480, "target": "home"},
    ]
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
async def test_manual_policy_belongs_to_room_and_ignores_invalid_targets(
    climate_server,
):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    hass.states.async_set("input_boolean.work", "off")
    rooms[1]["manual_duration"] = "indefinite"
    await manager.replace(
        0,
        {
            "rooms": rooms,
            "common_rules": [
                shared({"room_0": "home", "room_1": "home"}, required=True),
            ],
        },
    )
    for r in rooms:
        await manager.ctrl.async_mode(r["id"], True)

    async def set_work(state):
        hass.states.async_set("input_boolean.work", state)
        await hass.async_block_till_done()

    await set_work("unavailable")
    assert all(s["manual"] for s in manager.ctrl.status.values())
    assert "paused_profile" not in manager.ctrl.status["room_1"]
    await set_work("off")
    assert all(s["manual"] for s in manager.ctrl.status.values())
    # The local drying rule sets a fixed 19 °C instead of the scheduled profile.
    assert "paused_profile" not in manager.ctrl.status["room_1"]
    await set_work("on")
    assert not manager.ctrl.status["room_0"]["manual"]
    assert "paused_profile" not in manager.ctrl.status["room_0"]
    assert manager.ctrl.status["room_1"]["manual"]
    assert (
        manager.ctrl.status["room_1"]["paused_profile"] == rooms[1]["profiles"]["home"]
    )


@pytest.mark.asyncio
async def test_rule_changes_at_the_same_temperature_keep_manual(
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
        {"room_0": 21},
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
            "common_rules": [humidity, shared({"room_0": "home"})],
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
async def test_another_room_edit_preserves_min_duration(climate_server, monkeypatch):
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
    rule = shared({"room_0": "home", "room_1": "home"}, min_duration=5)
    config = {"rooms": rooms, "common_rules": [rule]}
    await manager.replace(0, config)
    old = manager.ctrl.planners["room_0"]
    now += timedelta(minutes=4)
    changed = deepcopy(config)
    changed["common_rules"][0]["targets"]["room_1"] = "idle"
    changed["common_rules"][0]["profile_group"] = {
        "profile": "Confort",
        "rooms": ["room_0"],
    }
    await manager.replace(1, changed)
    assert old.definition == manager.ctrl.planners["room_0"].definition
    hass.states.async_set("input_boolean.work", "off")
    await hass.async_block_till_done()
    assert manager.ctrl.status["room_0"]["source"] == "common"
    now += timedelta(minutes=1)
    await manager.ctrl.async_recalculate()
    assert manager.ctrl.status["room_0"]["source"] == "schedule"
    assert manager.ctrl.status["room_1"]["source"] == "common"


@pytest.mark.asyncio
async def test_migrated_template_resumes_on_changed_target(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    r = setup_rooms(hass)[1]
    r["rules"] = []
    r["profiles"]["away"]["temperature"] = 18
    hass.states.async_set("input_select.mode", "Absent")
    now = dt_util.now()
    old = mode_config(r)
    old["common_rules"].insert(
        0,
        {
            **old["common_rules"][0],
            "nom": "Congés",
            "origin": "vacation",
            "targets": {r["id"]: 19},
            "return_entity": "input_datetime.back",
        },
    )
    await manager.replace(0, upgrade_config(old))
    for when, target in [(now + timedelta(days=1), 19), (now - timedelta(days=1), 18)]:
        await manager.ctrl.async_mode("room_1", True)
        assert manager.ctrl.status["room_1"]["manual"]
        hass.states.async_set(
            "input_datetime.back",
            str(when),
            {"timestamp": when.timestamp(), "has_date": True, "has_time": True},
        )
        await hass.async_block_till_done()
        # The native template subscription alone must wake the controller.
        status = manager.ctrl.status["room_1"]
        assert not status["manual"] and status["target"] == target


@pytest.mark.asyncio
@pytest.mark.parametrize("version", [5, 6, 7, 8])
async def test_upgrade_preserves_rooms_manual_and_learning(climate_server, version):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    rule = shared({r["id"]: "home"}, required=True, min_duration=5)
    r["rules"][0].update(min_duration=8, enabled=False)
    r["rules"][1]["min_duration"] = 10
    hass.states.async_set("input_boolean.work", "off")
    await manager.replace(0, {"rooms": [r], "common_rules": [rule]})
    for i in range(5):
        rise(manager.learning.models[r["id"]], i + 1, 45)
    history = manager.learning.data()[r["id"]]["history"]
    await hass.config_entries.async_unload(entry.entry_id)
    path = manager.path
    raw = json.loads(await hass.async_add_executor_job(path.read_text))
    raw["version"] = version
    old_room = raw["config"]["rooms"][0]
    for old in [raw["config"]["common_rules"][0], *old_room["rules"]]:
        old["deactivation"] = old.pop("min_duration")
        old["activation"] = 12
    if version < 8:
        old_room["advance"] = 3
    if version < 7:
        raw["config"]["rooms"][0]["assignments"] = {"idle": "idle"}
    if version == 5:
        raw["config"]["common_rules"][0]["resume"] = True
    raw["memory"][r["id"]] = {"manual": True}
    await hass.async_add_executor_job(path.write_text, json.dumps(raw))
    assert await hass.config_entries.async_setup(entry.entry_id)
    restored = entry.runtime_data
    assert restored.config["common_rules"] == [rule]
    assert restored.ctrl.status[r["id"]]["manual"]
    assert restored.memory[r["id"]]["auto_target"] == 19
    assert restored.config["rooms"] == [r]
    backup = path.with_name(path.name + f".v{version}.bak")
    assert json.loads(await hass.async_add_executor_job(backup.read_text)) == raw
    assert _parse(export_yaml(restored.config)) == restored.config
    assert restored.learning.data()[r["id"]]["history"] == history
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data.revision == raw["revision"]
    assert entry.runtime_data.ctrl.status[r["id"]]["manual"]
    assert json.loads(await hass.async_add_executor_job(backup.read_text)) == raw
    assert json.loads(await hass.async_add_executor_job(path.read_text))["version"] == 9


@pytest.mark.asyncio
async def test_timer_restored_without_extending_on_reload(climate_server, monkeypatch):
    hass, entry, _ = climate_server
    r = setup_rooms(hass)[0]
    now = dt_util.now()
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    r.update(manual_duration=45, rules=[])
    config = {"common_rules": [], "rooms": [r]}
    assert _parse(export_yaml(config)) == config
    manager = entry.runtime_data
    await manager.replace(0, config)
    key = r["id"]
    await manager.ctrl.async_mode(key, True)
    until = now.timestamp() + 2700
    assert manager.ctrl.status[key]["manual_until"] == until
    now += timedelta(minutes=10)
    assert await hass.config_entries.async_reload(entry.entry_id)
    ctrl = entry.runtime_data.ctrl
    assert ctrl.status[key]["manual_until"] == until
    assert ctrl.status[key]["manual"]
    now += timedelta(minutes=36)
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert not entry.runtime_data.ctrl.status[key]["manual"]
    assert entry.runtime_data.ctrl.status[key]["manual_until"] is None


@pytest.mark.asyncio
async def test_local_rule_and_schedule_use_resolved_target(climate_server, monkeypatch):
    hass, entry, _ = climate_server
    now = dt_util.now().replace(hour=8, minute=0, second=0, microsecond=0) + timedelta(
        days=1
    )
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    r = setup_rooms(hass)[0]
    r["rules"] = r["rules"][:1]
    r["plans"][0]["week"] = [
        [
            {"start": 0, "end": 540, "target": "idle"},
            {"start": 540, "end": 600, "target": 18},
            {"start": 600, "end": 660, "target": "home"},
            {"start": 660, "end": 1440, "target": "idle"},
        ]
        for _ in range(7)
    ]
    manager = entry.runtime_data
    await manager.replace(0, {"rooms": [r], "common_rules": []})
    ctrl = manager.ctrl
    key = r["id"]
    await ctrl.async_mode(key, True)
    now += timedelta(hours=1)
    await ctrl.async_recalculate()
    assert ctrl.status[key]["manual"]  # Éco and the fixed slot are both 18 °C.
    hass.states.async_set("switch.plug_0", "on")
    await hass.async_block_till_done()
    assert not ctrl.status[key]["manual"] and ctrl.status[key]["target"] == 21
    await ctrl.async_mode(key, True)
    now += timedelta(hours=1)
    hass.states.async_set("switch.plug_0", "off")
    await hass.async_block_till_done()
    assert ctrl.status[key]["manual"]  # The planning takes over at 21 °C.
    now += timedelta(hours=1)
    await ctrl.async_recalculate()
    assert not ctrl.status[key]["manual"] and ctrl.status[key]["target"] == 18


@pytest.mark.parametrize(
    "duration", [True, False, 0, -1, 0.5, None, "60", "timed", [], 2**53]
)
def test_bad_manual_duration_rejected(duration):
    with pytest.raises(ValueError, match="Durée manuelle"):
        validate(
            {"common_rules": [], "rooms": [dict(room(0), manual_duration=duration)]}
        )


@pytest.mark.asyncio
async def test_null_storage_is_not_a_new_install(conditions_hass):
    hass = conditions_hass
    manager = Manager(hass, "corrupt")
    await hass.async_add_executor_job(lambda: manager.path.parent.mkdir(exist_ok=True))
    await hass.async_add_executor_job(manager.path.write_text, "null")
    with pytest.raises(ValueError, match="Version"):
        await manager.load()
    assert await hass.async_add_executor_job(manager.path.read_text) == "null"


@pytest.mark.asyncio
async def test_empty_interval_releases_orders_and_resumes_at_next_target(
    climate_server, monkeypatch
):
    """No fallback, no old retries and no automatic restart of an off valve."""
    hass, entry, _ = climate_server
    now = dt_util.now().replace(hour=8, minute=0, second=0, microsecond=0) + timedelta(
        days=1
    )
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    r = setup_rooms(hass)[0]
    key = r["id"]
    r["rules"] = r["rules"][:1]
    r["plans"][0]["week"] = [
        [dict(start=600, end=720, target="home")] for _ in range(7)
    ]
    orders = []

    async def record(call):
        orders.append(call.data["temperature"])

    hass.services.async_register("climate", "set_temperature", record)
    hass.states.async_set("input_boolean.work", "off")
    await entry.runtime_data.replace(
        0, {"rooms": [r], "common_rules": [shared({key: 19}, minimum=True)]}
    )
    await hass.async_block_till_done()
    ctrl = entry.runtime_data.ctrl

    async def check(source, sent):
        await hass.async_block_till_done()
        status = ctrl.status[key]
        assert status["source"] == source and not status["fault"]
        assert orders == sent
        if source == "gap":
            assert not status["pending"] and not status["manual"]
            assert status["command"] is status["target"] is status["profile"] is None
            assert ctrl.analysis[key]["planned"] is None

    await check("gap", [])
    assert ctrl.status[key]["next_target"] == 21
    assert ctrl.manual_command(key, 18.5, 18)["temperature"] == 18.5
    hass.states.async_set("input_boolean.work", "on")
    await check("common", [19])
    hass.states.async_set("switch.plug_0", "on")
    await check("rule", [19, 21])
    hass.states.async_set("switch.plug_0", "off")
    hass.states.async_set("input_boolean.work", "off")
    await check("gap", [19, 21])
    now += timedelta(seconds=90)
    await ctrl.async_recalculate()
    await check("gap", [19, 21])
    await ctrl.async_mode(key, True)
    await check("manual", [19, 21])
    assert await hass.config_entries.async_reload(entry.entry_id)
    ctrl = entry.runtime_data.ctrl
    await check("manual", [19, 21])
    now = now.replace(hour=10, minute=0)
    await ctrl.async_recalculate()
    await check("schedule", [19, 21, 21])
    assert ctrl.status[key]["next_target"] is None
    now += timedelta(hours=2)
    await ctrl.async_recalculate()
    await check("gap", [19, 21, 21])
    hass.states.async_set(r["climate"], "off", {"hvac_modes": ["heat", "off"]})
    await check("gap", [19, 21, 21])
    assert ctrl.status[key]["actual"] == "off"


@pytest.mark.asyncio
async def test_storage_and_yaml_keep_common_rule_order_and_scope(climate_server):
    """The dev.8 conversion keeps local rules, exceptions and inactive drafts."""
    hass, entry, _ = climate_server
    rooms = setup_rooms(hass)[:3]
    rooms[0].update(preheat=True, preheat_max=1.5, prestop=True)
    manager = entry.runtime_data
    await manager.replace(0, {"rooms": rooms, "common_rules": []})
    await hass.config_entries.async_unload(entry.entry_id)
    path = manager.path
    raw = json.loads(await hass.async_add_executor_job(path.read_text))
    raw["version"] = 7
    for index, item in enumerate(raw["config"]["rooms"]):
        item["advance"] = index * 1.5
    gate = shared(
        {"room_0": "away", "room_1": 18.5},
        nom="Congés",
        required=True,
        origin="vacation",
        profile_group={"profile": "Absent", "rooms": ["room_0"]},
        activation=2,
        deactivation=7,
        return_entity="input_datetime.back",
    )
    off = shared({"room_1": "idle"}, enabled=False, return_entity="")
    following = shared({"room_0": "idle", "room_2": "night"})
    rules = [gate, off, following]
    raw["config"]["common_rules"] = rules
    await hass.async_add_executor_job(path.write_text, json.dumps(raw))
    assert await hass.config_entries.async_setup(entry.entry_id)
    config = entry.runtime_data.config
    assert config["rooms"] == rooms
    first, disabled, last = config["common_rules"]
    assert last == following
    assert disabled == {k: v for k, v in off.items() if k != "return_entity"}
    before, *conditions = first["conditions"]
    assert (
        before["condition"] == "template"
        and "input_datetime.back" in before["value_template"]
    )
    assert dict(first, conditions=conditions) == {
        **{
            k: v
            for k, v in gate.items()
            if k not in ("return_entity", "activation", "deactivation")
        },
        "min_duration": 7,
    }
    assert _parse(json.dumps({"version": 5, "config": raw["config"]})) == config
    assert _parse(export_yaml(config)) == config
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert entry.runtime_data.config == config
    backup = path.with_name(path.name + ".v7.bak")
    assert json.loads(await hass.async_add_executor_job(backup.read_text)) == raw


@pytest.mark.asyncio
async def test_old_deadline_only_limits_the_rule_never_triggers_preheat(
    conditions_hass, monkeypatch
):
    hass = conditions_hass
    now = MONDAY - timedelta(minutes=15)
    monkeypatch.setattr(dt_util, "now", lambda: now)
    r = room(0)
    r.update(advance=3, rules=[], preheat=True, prestop=True)
    r["plans"][0]["week"][0] = [
        dict(start=0, end=420, target="idle"),
        dict(start=420, end=480, target="home"),
    ]
    absent = {"condition": "state", "entity_id": "input_select.mode", "state": "Absent"}
    rules = [
        shared(
            {r["id"]: 15},
            nom="Vacances",
            conditions=absent,
            return_entity="input_datetime.back",
        ),
        shared({r["id"]: 16}, nom="Absent", conditions=[absent]),
    ]
    old = {"common_rules": rules, "rooms": [r]}
    config = upgrade_config(old)
    validate(config)
    planner = Planner(config, config["rooms"][0])
    await planner.prepare(hass)
    hass.states.async_set("input_select.mode", "Absent")

    def decide():
        status, _, _ = planner.evaluate(
            now, hass.states.get, predict=lambda *_: {"state": "ready"}
        )
        return status["target"], "preheat" in status

    try:
        assert decide() == (16, False)
        attrs = dict(has_date=True, has_time=True, timestamp=MONDAY.timestamp())
        for state, extra in [
            ("unavailable", {}),
            ("unknown", {}),
            ("07:00", {"has_date": False}),
            ("2026-12-21", {"has_time": False}),
            ("invalid", {"timestamp": "bad"}),
        ]:
            hass.states.async_set("input_datetime.back", state, attrs | extra)
            assert decide() == (16, False)
        hass.states.async_set("input_datetime.back", str(MONDAY), attrs)
        assert decide() == (15, False)
        hass.states.async_set("input_select.mode", "Présent")
        assert decide() == (21, True)
        assert planner.auto_target == 18
        hass.states.async_set("input_select.mode", "Absent")
        now = MONDAY
        assert decide() == (16, False)
        now += timedelta(days=1)
        assert decide() == (16, False)
    finally:
        planner.conditions.close()


@pytest.mark.parametrize("version", [4, 5, 6])
def test_old_yaml_maps_only_stop_delay_to_min_duration(version):
    r = room(0)
    r["rules"][0].update(activation=30, enabled=False)
    r["rules"][1].update(deactivation=1440)
    old = {
        "rooms": [r],
        "common_rules": [
            shared({"room_0": 15}, activation=90, deactivation=10),
            shared({"room_0": "away"}, activation=5, deactivation=0),
        ],
    }
    expected = deepcopy(old)
    a, b = expected["common_rules"]
    x, y = expected["rooms"][0]["rules"]
    for rule in (a, b, x, y):
        rule.pop("activation", None)
        rule.pop("deactivation", None)
    a["min_duration"] = 10
    y["min_duration"] = 1440
    assert upgrade_config(old) == expected
    assert r["rules"][0]["activation"] == 30
    assert _parse(json.dumps({"version": version, "config": old})) == expected
    assert _parse(export_yaml(expected)) == expected
    r["rules"][0]["activation"] = -1
    with pytest.raises(ValueError, match="Ancien délai"):
        _parse(json.dumps({"version": version, "config": old}))
