"""Integration with native checkers, event routing, and the room-local schedule."""

import asyncio
import json
from copy import deepcopy
from datetime import timedelta
from itertools import cycle
from unittest.mock import Mock, patch

import pytest
import pytest_asyncio
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
from homeassistant.core import Context, CoreState, callback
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
        "delay": 0,
        "contacts": [],
        "strategy": "heating",
        "profiles": {
            "home": {"name": "Confort", "temperature": 21, "tolerance": 0},
            "idle": {"name": "Éco", "temperature": 18, "tolerance": 0},
            "night": {"name": "Nuit", "temperature": 17, "tolerance": 0},
            "away": {"name": "Absent", "temperature": 16, "tolerance": 0},
        },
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
async def test_stagger_initial_orders_and_retries_for_nine_valves(manager, monkeypatch):
    hass = manager.hass
    now = dt_util.now().replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    monkeypatch.setattr(dt_util, "now", lambda: now)
    gaps = cycle([1.25, 1.75, 1.5, 1])

    def jitter(low, high):
        assert (low, high) == (1, 2)
        return next(gaps)

    monkeypatch.setattr("custom_components.climate_manager.controller.uniform", jitter)
    calls = []

    @callback
    def record(call):
        calls.append((now.timestamp(), dict(call.data)))

    hass.services.async_register("climate", "set_temperature", record)
    hass.states.async_set("switch.shared", "off")
    ctrl = await install(manager, *shared_rooms(9))
    hass.states.async_set("switch.shared", "on")
    await hass.async_block_till_done()
    assert len(calls) == 1
    assert sum("sent" in state for state in ctrl.memory.values()) == 1
    assert all(state["target"] == 22 for state in ctrl.status.values())
    # Recalculating all rooms must not move any reserved time.
    deadlines = ctrl._timers.copy()
    await ctrl.async_recalculate()
    assert ctrl._timers == deadlines

    end = now.timestamp() + 60
    for _ in range(40):
        due, key = min((value[0], k) for k, value in ctrl._timers.items())
        if due >= end:
            break
        assert due > now.timestamp()
        now = now.fromtimestamp(due, now.tzinfo)
        await ctrl._refresh(key)
        await hass.async_block_till_done()
    assert len(calls) == 18
    for start in (0, 9):
        batch = calls[start : start + 9]
        assert len({data["entity_id"] for _, data in batch}) == 9
        assert all(data["temperature"] == 22 for _, data in batch)
        assert all(("hvac_mode" in data) == (start == 0) for _, data in batch)
        intervals = [batch[i][0] - batch[i - 1][0] for i in range(1, 9)]
        assert min(intervals) >= 1 and max(intervals) <= 2
        assert len(set(intervals)) > 1
    for key, memory in ctrl.memory.items():
        assert memory["sent"] == next(
            t for t, data in calls if data["entity_id"] == f"climate.{key}"
        )
        assert memory["step"] == 1


@pytest.mark.asyncio
async def test_waiting_valves_recheck_manual_target_and_pause(manager, monkeypatch):
    hass = manager.hass
    now = dt_util.now().replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    monkeypatch.setattr(dt_util, "now", lambda: now)
    calls = []

    @callback
    def record(call):
        calls.append((call.data["entity_id"], call.data["temperature"]))

    hass.services.async_register("climate", "set_temperature", record)
    hass.states.async_set("switch.shared", "on")
    ctrl = await install(manager, *shared_rooms(5))
    assert calls == [("climate.room_0", 22)]
    await ctrl.async_mode("room_1", True)
    await ctrl.async_force("room_2", "night")
    assert not ctrl.status["room_2"]["manual"]
    assert not ctrl.status["room_2"]["pending"]
    # Several late timers in one turn still release only one current order.
    now += timedelta(seconds=12)
    await ctrl.async_recalculate()
    await hass.async_block_till_done()
    assert calls == [("climate.room_0", 22), ("climate.room_2", 17)]
    assert "sent" not in ctrl.memory["room_3"]
    await ctrl.async_enable(False)
    now += timedelta(seconds=300)
    await ctrl.async_recalculate()
    await hass.async_block_till_done()
    assert not ctrl._waiting and len(calls) == 2
    assert ctrl.status["room_1"]["manual"]


@pytest.mark.asyncio
async def test_changes_while_waiting_for_first_send(manager, monkeypatch):
    hass = manager.hass
    now = dt_util.now() + timedelta(days=1)
    monkeypatch.setattr(dt_util, "now", lambda: now)
    calls = []

    @callback
    def record(call):
        calls.append(call.data["entity_id"])

    hass.services.async_register("climate", "set_temperature", record)
    hass.states.async_set("switch.shared", "on")
    ctrl = await install(manager, *shared_rooms(4))
    for i, value, context in [
        (1, 22, None),
        (2, 20, None),
        (3, 22, Context(user_id="me")),
    ]:
        valve = hass.states.get(f"climate.room_{i}")
        hass.states.async_set(
            valve.entity_id,
            "heat",
            dict(valve.attributes, temperature=value),
            context=context,
        )
    await hass.async_block_till_done()
    now += timedelta(seconds=12)
    await ctrl.async_recalculate()
    assert calls == ["climate.room_0"]
    assert not ctrl.status["room_1"]["manual"]
    assert ctrl.status["room_2"]["manual"] and ctrl.status["room_3"]["manual"]
    assert not ctrl._waiting


@pytest.mark.asyncio
async def test_late_retry_survives_reload_and_stops_on_confirmation(
    manager, monkeypatch
):
    hass = manager.hass
    now = dt_util.now().replace(minute=0, second=0, microsecond=0) + timedelta(days=1)
    monkeypatch.setattr(dt_util, "now", lambda: now)
    calls = []

    @callback
    def record(call):
        calls.append(dict(call.data))

    hass.services.async_register("climate", "set_temperature", record)
    hass.states.async_set("switch.shared", "on")
    ctrl = await install(manager, *shared_rooms(1))
    now += timedelta(seconds=180)
    await ctrl.async_recalculate()
    assert len(calls) == 2 and ctrl.status["room_0"]["fault"]
    assert ctrl.memory["room_0"]["retry"] == now.timestamp()
    await manager.stop()
    await manager.load()
    await manager.start()
    ctrl = manager.ctrl
    assert len(calls) == 2 and ctrl.status["room_0"]["fault"]
    assert ctrl._timers["room_0"][0] == now.timestamp() + 120
    valve = hass.states.get("climate.room_0")
    hass.states.async_set(
        valve.entity_id, "heat", dict(valve.attributes, temperature=22)
    )
    await hass.async_block_till_done()
    assert not ctrl.status["room_0"]["fault"]
    now += timedelta(minutes=30)
    await ctrl.async_recalculate()
    assert len(calls) == 2


@pytest.mark.asyncio
async def test_startup_waits_for_plug_and_keeps_manual_room(manager):
    """A missing plug must not send the schedule first or restart the delay."""
    hass = manager.hass
    office, other = shared_rooms(2)
    office["profiles"]["idle"]["temperature"] = 18.5
    office["rules"][0]["temperature"] = 20.5
    orders = []

    @callback
    def send(call):
        orders.append((call.data["entity_id"], call.data["temperature"]))

    hass.services.async_register("climate", "set_temperature", send)
    with patch.object(hass, "state", CoreState.starting):
        ctrl = await install(manager, office, other)
        assert manager.live_state()["startup_until"] == 0
        assert ctrl.status["room_0"]["target"] == 18.5
        assert not ctrl.status["room_0"]["pending"] and not orders

    before = dt_util.utcnow()
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    until = manager.live_state()["startup_until"]
    assert before.timestamp() + 60 <= until <= dt_util.utcnow().timestamp() + 60
    await ctrl.async_mode("room_1", True)
    # A TRV can briefly publish its frost setting while HA restores entities.
    climate = other["climate"]
    attrs = hass.states.get(climate).attributes
    hass.states.async_set(climate, "heat", dict(attrs, temperature=5))
    await hass.async_block_till_done()
    assert ctrl.status["room_1"]["manual"]
    hass.states.async_set(climate, "heat", attrs)
    hass.states.async_set("switch.shared", "on")
    await hass.async_block_till_done()
    assert ctrl.status["room_0"]["target"] == 20.5
    assert not orders

    # Editing a room replaces the controller. Fire its actual scheduled callback.
    config = deepcopy(manager.config)
    config["rooms"][0]["name"] = "Bureau"
    with patch(
        "custom_components.climate_manager.controller.async_track_point_in_utc_time"
    ) as track:
        await manager.replace(manager.revision, config)
        assert manager.live_state()["startup_until"] == until and not orders
        (wake,) = [
            cb
            for _, cb, due in (c.args for c in track.call_args_list)
            if due.timestamp() == until
        ]
        wake(None)
        await hass.async_block_till_done()
    assert manager.live_state()["startup_until"] is None
    assert manager.ctrl.status["room_1"]["manual"]
    assert orders == [("climate.room_0", 20.5)]


@pytest.mark.asyncio
async def test_one_sensor_pass_per_burst(climate_server, monkeypatch):
    hass, entry, _ = climate_server
    hass.states.async_set("switch.shared", "off")
    rooms = shared_rooms(7)
    ctrl = await install(entry.runtime_data, *rooms)

    # Exercise the fast path deterministically. Actual disk writes can take
    # longer than MAX_BATCH_WAIT on CI. The slow path is covered below.
    async def immediate_save():
        pass

    monkeypatch.setattr(ctrl, "save", immediate_save)
    seen = []
    refresh = DecisionSensor.refresh

    def track(sensor):
        refresh(sensor)
        if sensor.field == "target":
            seen.append((sensor.key, sensor.native_value))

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
    learning = entry.runtime_data.learning
    with patch.object(learning, "sample", wraps=learning.sample) as sample:
        hass.states.async_set(entity, "heat", {**attrs, "temperature": 20})
        ctrl._queue("room_1")
        await hass.async_block_till_done()
        assert sample.called and all(
            set(call.args[0]) == {"room_0"} for call in sample.call_args_list
        )
    assert seen == [("room_0", None)]
    assert (
        hass.states.get("switch.climate_manager_room_0_suivi_automatique").state
        == "off"
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("slow", [False, True])
async def test_batch_across_journal_writes(manager, slow, monkeypatch):
    hass = manager.hass
    now = dt_util.now() + timedelta(days=1)
    monkeypatch.setattr(dt_util, "now", lambda: now)
    hass.states.async_set("switch.shared", "off")
    rooms = shared_rooms(2)
    await install(manager, *rooms)
    await hass.async_block_till_done()
    snapshots, commands = [], []
    published = asyncio.Event()
    writes = 0

    @callback
    def record(_changed):
        snapshots.append(sorted(s["target"] for s in manager.ctrl.status.values()))
        published.set()

    @callback
    def send(call):
        nonlocal now
        commands.append(call.data["entity_id"])
        # Let both writes proceed in one batch, outside the valve spacing window.
        now += timedelta(seconds=3)

    async def save():
        # A slow second write must not hold the first decision indefinitely.
        nonlocal writes
        writes += 1
        if slow and writes == 2:
            await asyncio.wait_for(published.wait(), 2)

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
        send.assert_called_once_with(manager.hass, DOMAIN, None)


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
        "gap": None,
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
    assert ctrl.status["mix"]["command"] is None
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
async def test_invalid_time_helper_recovers_without_reload(manager, monkeypatch):
    hass = manager.hass
    now = dt_util.now().replace(hour=9, minute=0, second=0, microsecond=0) + timedelta(
        days=1
    )
    monkeypatch.setattr(dt_util, "now", lambda: now)
    key = "input_datetime.start"
    hass.states.async_set(key, "invalid", {"hour": 25, "minute": 0, "second": 0})
    room = make_room("time", [{"condition": "time", "after": key}])
    room["rules"][0]["required"] = True
    ctrl = await install(manager, room)
    assert ctrl.status["time"]["error_code"] == "room_rule_unavailable"

    # HA defaults a missing second to 59 for input_datetime conditions.
    hass.states.async_set(key, "09:05:00", {"hour": 9, "minute": 5})
    await hass.async_block_till_done()
    assert ctrl._timers["time"][0] == now.timestamp() + 359
    assert ctrl.status["time"]["target"] == 18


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


@pytest.mark.asyncio
@pytest.mark.parametrize("user", [False, True])
async def test_cancelled_order_after_reload(manager, user):
    """A rule ends before a slow valve replies. A real user still has priority."""
    hass = manager.hass
    commands = []

    @callback
    def send(call):
        commands.append((call.data["hvac_mode"], call.data["temperature"]))

    hass.services.async_register("climate", "set_temperature", send)
    hass.states.async_set("switch.shared", "off")
    await install(manager, *shared_rooms(1))
    for value in ("on", "off"):
        hass.states.async_set("switch.shared", value)
        await hass.async_block_till_done()
    assert commands == [("heat", 22)]
    assert not manager.ctrl.status["room_0"]["pending"]
    await manager.stop()
    await manager.load()
    await manager.start()
    state = hass.states.get("climate.room_0")
    hass.states.async_set(
        state.entity_id,
        "heat",
        {**state.attributes, "temperature": 22},
        context=Context(user_id="user") if user else None,
    )
    await hass.async_block_till_done()
    assert manager.ctrl.status["room_0"]["manual"] is user
    assert commands == ([("heat", 22)] if user else [("heat", 22), ("heat", 18)])
