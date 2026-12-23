"""Integration with native checkers, event routing, and the room-local schedule."""

import asyncio
import json
from copy import deepcopy
from datetime import timedelta
from unittest.mock import Mock, patch

import pytest
import pytest_asyncio
from homeassistant.core import callback
from homeassistant.helpers import condition
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from custom_components.climate_manager.const import DOMAIN
from custom_components.climate_manager.controller import Controller
from custom_components.climate_manager.manager import Manager
from custom_components.climate_manager.sensor import DecisionSensor


@pytest_asyncio.fixture
async def manager(conditions_hass):
    manager = Manager(conditions_hass, "conditions")
    await manager.load()
    await manager.start()
    try:
        yield manager
    finally:
        await manager.stop()


def make_room(key, conditions, target="idle"):
    return {
        "id": key,
        "name": key,
        "climate": f"climate.{key}",
        "simulation": True,
        "delay": 0,
        "advance": 0,
        "contacts": [],
        "profiles": {"home": 21, "idle": 18, "night": 17, "away": 16},
        "plans": [
            {
                "name": "Normal",
                "conditions": [],
                "week": [
                    [{"start": 0, "end": 1440, "target": target}]
                    if target is not None
                    else []
                    for _ in range(7)
                ],
            }
        ],
        "rules": [{"nom": "Règle", "temperature": 22, "conditions": conditions}],
    }


async def install(manager, *rooms):
    for room in rooms:
        manager.hass.states.async_set(
            room["climate"],
            "heat",
            {"temperature": 18, "hvac_modes": ["heat", "off"], "supported_features": 1},
        )
    await manager.replace(manager.revision, {**manager.config, "rooms": list(rooms)})
    await manager.hass.async_block_till_done()
    return manager.ctrl


def shared_rooms(count):
    rule = {"condition": "state", "entity_id": "switch.shared", "state": "on"}
    return [make_room(f"room_{i}", [rule]) for i in range(count)]


@pytest.mark.asyncio
async def test_one_sensor_pass_per_burst(climate_server, monkeypatch):
    hass, entry, _ = climate_server
    hass.states.async_set("switch.shared", "off")
    rooms = shared_rooms(7)
    ctrl = await install(entry.runtime_data, *rooms)
    seen = []
    refresh = DecisionSensor.refresh

    def track(sensor, room):
        refresh(sensor, room)
        seen.append(
            (sensor.key, hass.states.get(sensor.entity_id).attributes["target"])
        )

    monkeypatch.setattr(DecisionSensor, "refresh", track)
    for state, target in (("on", 22), ("off", 18)):
        hass.states.async_set("switch.shared", state)
        await hass.async_block_till_done()
        assert sorted(seen) == [(room["id"], target) for room in rooms]
        seen.clear()
    hass.states.async_set("switch.shared", "off", {"other": 1})
    await hass.async_block_till_done()
    assert not seen

    # An unchanged room at the end must still release the previous update.
    entity = rooms[0]["climate"]
    attrs = hass.states.get(entity).attributes
    hass.states.async_set(entity, "heat", {**attrs, "temperature": 20})
    ctrl._queue("room_1")
    await hass.async_block_till_done()
    assert len(seen) == len(rooms)
    assert hass.states.get("sensor.climate_manager_room_0").attributes["actual"] == 20


@pytest.mark.asyncio
@pytest.mark.parametrize("slow", [False, True])
async def test_batch_across_journal_writes(manager, slow, monkeypatch):
    hass = manager.hass
    hass.states.async_set("switch.shared", "off")
    rooms = shared_rooms(2)
    await install(manager, *rooms)
    await manager.replace(
        manager.revision,
        {**manager.config, "rooms": [{**r, "simulation": False} for r in rooms]},
    )
    await hass.async_block_till_done()
    snapshots, commands = [], []
    published = asyncio.Event()

    @callback
    def record():
        snapshots.append(sorted(s["target"] for s in manager.ctrl.status.values()))
        published.set()

    @callback
    def send(call):
        commands.append(call.data["entity_id"])

    async def save():
        # A slow second write must not hold the first decision indefinitely.
        if slow and commands:
            await asyncio.wait_for(published.wait(), 2)
        await asyncio.sleep(0)

    hass.services.async_register("climate", "set_temperature", send)
    monkeypatch.setattr(manager.ctrl, "save", save)
    unsubscribe = async_dispatcher_connect(hass, DOMAIN, record)
    try:
        hass.states.async_set("switch.shared", "on")
        await hass.async_block_till_done()
        assert sorted(commands) == ["climate.room_0", "climate.room_1"]
        assert snapshots == ([[18, 22], [22, 22]] if slow else [[22, 22]])
    finally:
        unsubscribe()


@pytest.mark.asyncio
async def test_stop_cancels_pending_notification(manager):
    await manager.hass.async_block_till_done()
    with patch(
        "custom_components.climate_manager.manager.async_dispatcher_send"
    ) as send:
        manager.notify()
        manager.notify()
        await manager.stop()
        await manager.hass.async_block_till_done()
        send.assert_not_called()
        await manager.start()
        manager.notify()
        await manager.hass.async_block_till_done()
        send.assert_called_once_with(manager.hass, DOMAIN)


@pytest.mark.asyncio
async def test_schedule_is_private_to_the_room_and_variant(manager):
    hass = manager.hass
    profile = {
        "condition": "state",
        "entity_id": "schedule.internal",
        "attribute": "target",
        "state": "idle",
    }
    rules = [
        {
            "or": [
                profile,
                {
                    "condition": "state",
                    "entity_id": "input_boolean.guest",
                    "state": "on",
                },
            ]
        }
    ]
    hass.states.async_set("input_boolean.guest", "off")
    # An unrelated real schedule with the same name must never be replaced or observed.
    hass.states.async_set("schedule.internal", "on", {"target": "night"})
    occupied = make_room("office", rules, "home")
    variant = deepcopy(make_room("dummy", rules)["plans"][0])
    variant.update(name="Repos", conditions=[{**profile, "state": "home"}])
    occupied["plans"].append(variant)
    ctrl = await install(
        manager,
        occupied,
        make_room("gap", rules, None),
        make_room("night", rules, "night"),
        make_room(
            "off",
            [
                {
                    "condition": "schedule.is_off",
                    "target": {"entity_id": "schedule.internal"},
                }
            ],
            None,
        ),
        make_room(
            "fixed",
            [
                {
                    "condition": "numeric_state",
                    "entity_id": "schedule.internal",
                    "attribute": "target",
                    "above": 19,
                }
            ],
            20,
        ),
    )
    assert ctrl.status["office"]["plan"] == "Repos"
    assert {k: v["target"] for k, v in ctrl.status.items()} == {
        "office": 22,
        "gap": 18,
        "night": 17,
        "off": 22,
        "fixed": 22,
    }
    assert hass.states.get("schedule.internal").attributes["target"] == "night"
    assert "schedule.internal" not in ctrl._watched
    assert manager.config["rooms"][0]["rules"][0]["conditions"] == rules
    assert json.loads(manager.path.read_text())["config"] == manager.config


@pytest.mark.asyncio
async def test_template_and_platform_subscriptions_are_local_and_removed(
    manager, monkeypatch
):
    hass = manager.hass
    hass.states.async_set("input_boolean.guest", "off")
    hass.states.async_set("switch.light", "off")
    item = make_room(
        "guest",
        [
            {
                "condition": "template",
                "value_template": "{{ is_state('input_boolean.guest', 'on') }}",
            }
        ],
    )
    other = make_room(
        "other",
        [{"condition": "switch.is_on", "target": {"entity_id": "switch.light"}}],
    )
    queued = []
    queue = Controller._queue

    def track(controller, key):
        queued.append(key)
        queue(controller, key)

    monkeypatch.setattr(Controller, "_queue", track)
    ctrl = await install(manager, item, other)
    guest = ctrl.planners["guest"]
    evaluate = Mock(wraps=guest.evaluate)
    monkeypatch.setattr(guest, "evaluate", evaluate)
    assert not guest.conditions.poll
    hass.states.async_set("sensor.unrelated", "42")
    hass.states.async_set("switch.light", "on")
    await hass.async_block_till_done()
    assert not evaluate.called and ctrl.status["other"]["target"] == 22
    hass.states.async_set("input_boolean.guest", "on")
    await hass.async_block_till_done()
    assert evaluate.call_count == 1 and ctrl.status["guest"]["target"] == 22
    await manager.replace(manager.revision, {**manager.config, "rooms": []})
    queued.clear()
    hass.states.async_set("input_boolean.guest", "off")
    hass.states.async_set("switch.light", "off")
    await hass.async_block_till_done()
    assert not queued and evaluate.call_count == 1
    assert not ctrl._timers and not ctrl._listeners


@pytest.mark.asyncio
async def test_exact_duration_and_recovery(manager, monkeypatch):
    hass = manager.hass
    hass.states.async_set("binary_sensor.door", "on")
    start = hass.states.get("binary_sensor.door").last_changed
    now = dt_util.as_local(start).replace(microsecond=0) + timedelta(seconds=1)
    monkeypatch.setattr(dt_util, "now", lambda: now)
    monkeypatch.setattr(dt_util, "utcnow", lambda: now)
    ctrl = await install(
        manager,
        make_room(
            "test",
            [
                {
                    "condition": "state",
                    "entity_id": "binary_sensor.door",
                    "state": "on",
                    "for": {"seconds": 10},
                }
            ],
        ),
    )
    assert ctrl.status["test"]["target"] == 18
    assert not ctrl.planners["test"].conditions.poll
    assert (
        abs(
            ctrl._timers["test"][0]
            - min(start.timestamp() + 10.001, (int(now.timestamp()) // 1800 + 1) * 1800)
        )
        < 0.01
    )
    now += timedelta(seconds=11)
    await ctrl._refresh("test")
    assert ctrl.status["test"]["target"] == 22
    hass.states.async_set("binary_sensor.door", "unavailable")
    await hass.async_block_till_done()
    assert ctrl.status["test"]["target"] == 18


@pytest.mark.asyncio
async def test_native_validation_before_swap_and_no_recompilation(manager):
    hass = manager.hass
    hass.states.async_set("sensor.x", "64")
    hass.states.async_set("input_number.limit", "65")
    source = {
        "condition": "numeric_state",
        "entity_id": "sensor.x",
        "above": "input_number.limit",
    }
    room = make_room("test", [{"not": [source]}])
    with patch.object(
        condition,
        "async_validate_condition_config",
        wraps=condition.async_validate_condition_config,
    ) as validate:
        ctrl = await install(manager, room)
        assert validate.await_count > 0
        validate.reset_mock()
        assert ctrl.status["test"]["target"] == 22
        for value in ["unavailable", "nan", "65", "66"]:
            hass.states.async_set("sensor.x", value)
            await hass.async_block_till_done()
            assert ctrl.status["test"]["target"] == (22 if value == "65" else 18)
        hass.states.async_set("input_number.limit", "70")
        await hass.async_block_till_done()
        assert ctrl.status["test"]["target"] == 22
        validate.assert_not_awaited()
    before = manager.path.read_bytes()
    for bad in [
        {"condition": "trigger", "id": "auto"},
        {"condition": "invalid.unknown"},
        {"not": []},
        {**source, "enabled": False},
    ]:
        with pytest.raises(ValueError):
            await manager.replace(
                1, {**manager.config, "rooms": [make_room("test", [bad])]}
            )
        assert (
            manager.ctrl is ctrl
            and manager.revision == 1
            and manager.path.read_bytes() == before
        )
    hass.states.async_set("sensor.x", "80")
    await hass.async_block_till_done()
    assert ctrl.status["test"]["target"] == 18


@pytest.mark.asyncio
async def test_native_sun_and_zone(manager):
    hass = manager.hass
    hass.states.async_set(
        "zone.home", "1", {"latitude": 45, "longitude": 4, "radius": 150}
    )
    hass.states.async_set("person.alex", "home", {"latitude": 45, "longitude": 4})
    zone = make_room(
        "zone", [{"condition": "zone", "zone": "zone.home", "entity_id": "person.alex"}]
    )
    sun = make_room(
        "sun", [{"condition": "sun", "after": "sunrise", "after_offset": "00:30:00"}]
    )
    ctrl = await install(manager, zone, sun)
    assert ctrl.status["zone"]["target"] == 22
    assert ctrl.planners["sun"].conditions.sun_events == {
        ("sunrise", timedelta(minutes=30))
    }
    hass.states.async_set("person.alex", "not_home", {"latitude": 47, "longitude": 4})
    await hass.async_block_till_done()
    assert ctrl.status["zone"]["target"] == 18


@pytest.mark.asyncio
async def test_mixed_schedule_and_real_entities(manager):
    hass = manager.hass
    hass.states.async_set("schedule.school", "off")
    item = make_room(
        "mix",
        [
            {
                "condition": "state",
                "entity_id": ["schedule.internal", "schedule.school"],
                "match": "any",
                "state": "on",
            }
        ],
        None,
    )
    ctrl = await install(manager, item)
    assert ctrl.status["mix"]["target"] == 18
    hass.states.async_set("schedule.school", "on")
    await hass.async_block_till_done()
    assert ctrl.status["mix"]["target"] == 22
    assert "schedule.internal" not in ctrl._watched


@pytest.mark.asyncio
async def test_numeric_template_binds_state_and_tracks_other_entities(manager):
    hass = manager.hass
    hass.states.async_set("sensor.humidity", "55")
    hass.states.async_set("input_number.offset", "0")
    item = make_room(
        "humidity",
        [
            {
                "condition": "numeric_state",
                "entity_id": "sensor.humidity",
                "value_template": "{{ state.state | float + states('input_number.offset') | float }}",
                "above": 56,
            }
        ],
    )
    ctrl = await install(manager, item)
    assert ctrl.status["humidity"]["target"] == 18
    hass.states.async_set("input_number.offset", "2")
    await hass.async_block_till_done()
    assert ctrl.status["humidity"]["target"] == 22
    hass.states.async_set("sensor.humidity", "49")
    await hass.async_block_till_done()
    assert ctrl.status["humidity"]["target"] == 18


@pytest.mark.asyncio
async def test_time_helper_reschedules_at_the_exact_second(manager, monkeypatch):
    hass = manager.hass
    now = dt_util.now().replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(
        days=1
    )
    monkeypatch.setattr(dt_util, "now", lambda: now)
    hass.states.async_set(
        "input_datetime.start", "09:05:07", {"hour": 9, "minute": 5, "second": 7}
    )
    ctrl = await install(
        manager,
        make_room("time", [{"condition": "time", "after": "input_datetime.start"}]),
    )
    assert ctrl._timers["time"][0] == now.timestamp() + 307
    assert ctrl.status["time"]["target"] == 18
    hass.states.async_set(
        "input_datetime.start", "09:01:14", {"hour": 9, "minute": 1, "second": 14}
    )
    await hass.async_block_till_done()
    assert ctrl._timers["time"][0] == now.timestamp() + 74
    now += timedelta(seconds=74)
    await ctrl._refresh("time")
    assert ctrl.status["time"]["target"] == 22
