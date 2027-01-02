"""Black-box controller regressions using HA's event bus and a simulated valve."""

import asyncio
import json
import threading
import time
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
import pytest_asyncio
from benchmark_conditions import setup_rooms
from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import Unauthorized
from homeassistant.util import dt as dt_util

from custom_components.climate_manager import api
from custom_components.climate_manager import manager as manager_module
from custom_components.climate_manager.config_yaml import export_yaml, preview
from custom_components.climate_manager.controller import Controller
from custom_components.climate_manager.manager import Manager
from custom_components.climate_manager.thermal import MINUTE, Reading
from custom_components.climate_manager.validation import validate


@pytest.fixture
def config():
    room = {
        "id": "office",
        "name": "Bureau",
        "climate": "climate.office",
        "contacts": [],
        "delay": 2,
        "strategy": "heating",
        "profiles": {
            "home": {"name": "Confort", "temperature": 20.5, "tolerance": 0},
            "idle": {"name": "Éco", "temperature": 18, "tolerance": 0},
            "night": {"name": "Nuit", "temperature": 17, "tolerance": 0},
            "away": {"name": "Absent", "temperature": 16, "tolerance": 0},
        },
        "plans": [
            {
                "name": "Standard",
                "conditions": [],
                "week": [
                    [{"start": 0, "end": 1440, "target": "home"}] for _ in range(7)
                ],
            }
        ],
        "rules": [],
    }
    return {"common_rules": [], "rooms": [room]}


def test_reject_duplicate_heater(config):
    other = deepcopy(config["rooms"][0])
    other.update(id="other", name="Autre")
    config["rooms"].append(other)
    with pytest.raises(ValueError):
        validate(config)


@pytest.mark.parametrize(
    "change",
    [
        {"unknown": True},
        {"climate": "sensor.office"},
        {"temperature_sensor": "climate.office"},
        {"humidity_sensor": None},
        {"temperature_sensor": "sensor.office", "humidity_sensor": "sensor.office"},
        {"advance": 2},
    ],
)
def test_reject_unsafe_configuration(config, change):
    config["rooms"][0].update(change)
    with pytest.raises(ValueError):
        validate(config)


def valve(hass, **changes):
    attrs = {
        "hvac_modes": ["heat", "off"],
        "supported_features": 1,
        "temperature": 18,
        "min_temp": 5,
        "max_temp": 25,
        "target_temp_step": 0.5,
    }
    hass.states.async_set("climate.office", "heat", attrs | changes)


@pytest_asyncio.fixture
async def rig(tmp_path, config):
    hass = HomeAssistant(str(tmp_path))
    await hass.async_start()
    valve(hass)
    journal = []
    memory = {}

    async def record(call):
        journal.append((call.service, dict(call.data)))

    async def save():
        # A JSON round-trip rules out accidental references to mutable memory.
        journal.append(("save", json.loads(json.dumps(memory))))

    for name in ("set_temperature", "set_hvac_mode", "turn_on", "turn_off"):
        hass.services.async_register("climate", name, record)

    active = []

    async def start(write=save):
        validate(config)
        controller = Controller(hass, config, memory, write, lambda: None)
        active.append(controller)
        await controller.async_start()
        await hass.async_block_till_done()
        return controller

    async def stop():
        await active.pop().async_stop()
        await hass.async_block_till_done()
        memory.clear()
        for kind, snapshot in reversed(journal):
            if kind == "save":
                memory.update(deepcopy(snapshot))
                break

    try:
        yield hass, journal, start, stop
    finally:
        while active:
            await stop()
        await hass.async_stop()


def orders(journal):
    return [service for service, _ in journal if service != "save"]


@pytest.mark.asyncio
async def test_manual_survives_reload_and_profile_change(rig, config):
    hass, journal, start, stop = rig
    config["rooms"][0]["manual_duration"] = "indefinite"
    controller = await start()
    assert orders(journal) == ["set_temperature"]
    assert journal[0][0] == "save"
    assert journal[0][1].get("office")
    # The user moves the slider while the first order is awaiting confirmation.
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": "climate.office", "temperature": 22},
        blocking=True,
        context=Context(user_id="user"),
    )
    await hass.async_block_till_done()
    assert controller.status["office"]["manual"] is True
    valve(hass, temperature=22)
    await stop()
    config["rooms"][0]["profiles"]["home"]["temperature"] = 21
    controller = await start()
    assert controller.status["office"]["manual"] is True
    assert len(orders(journal)) == 2  # initial order and user command
    await controller.async_mode("office", False)
    await hass.async_block_till_done()
    assert len(orders(journal)) == 3


@pytest.mark.asyncio
async def test_storage_failure_cannot_dispatch(rig):
    _, journal, start, _ = rig

    async def fail():
        raise OSError("read-only storage")

    try:
        controller = await start(fail)
    except OSError:
        pass  # setup may reject the entire controller or signal per-room failure
    else:
        assert controller.status["office"]["error"]
    assert orders(journal) == []


@pytest.mark.asyncio
async def test_missing_contact_blocks_heating_and_stopped_controller_stays_stopped(
    rig, config
):
    hass, journal, start, stop = rig
    config["rooms"][0].update(contacts=["binary_sensor.window"])
    await start()
    assert orders(journal) == []
    hass.states.async_set("binary_sensor.window", "off")
    await hass.async_block_till_done()
    assert orders(journal) == ["set_temperature"]
    await stop()
    hass.states.async_set("binary_sensor.window", "on", timestamp=time.time() - 130)
    await hass.async_block_till_done()
    assert orders(journal) == ["set_temperature"]


@pytest.mark.asyncio
async def test_window_startup_and_reloading_during_closure(rig, config):
    hass, journal, start, stop = rig
    window = "binary_sensor.window"
    config["rooms"][0]["contacts"] = [window]
    hass.states.async_set(window, "on", timestamp=time.time() - 130)
    controller = await start()
    status = controller.status["office"]
    assert status["target"] == "off" and status["wait_until"] is None
    assert orders(journal) == ["set_hvac_mode"]
    hass.states.async_set(
        "climate.office", "off", hass.states.get("climate.office").attributes
    )
    hass.states.async_set(window, "off")
    await hass.async_block_till_done()
    due = hass.states.get(window).last_changed.timestamp() + 120
    assert controller.status["office"]["wait_until"] == due
    assert controller.status["office"]["target"] == "off"
    await stop()
    controller = await start()
    assert controller.status["office"]["wait_until"] == due
    await controller.async_mode("office", True)
    assert controller.status["office"]["wait_until"] is None
    await controller.async_mode("office", False)
    assert controller.status["office"]["wait_until"] == due
    assert orders(journal) == ["set_hvac_mode"]


@pytest.mark.asyncio
async def test_rapid_open_close_before_first_refresh(rig, config):
    hass, journal, start, _ = rig
    window = "binary_sensor.window"
    config["rooms"][0]["contacts"] = [window]
    valve(hass, temperature=20.5)
    hass.states.async_set(window, "off")
    controller = await start()
    hass.states.async_set(window, "on")
    hass.states.async_set(window, "off")
    await hass.async_block_till_done()
    assert controller.status["office"]["wait_until"] is None
    assert controller.status["office"]["target"] == 20.5
    assert not orders(journal)
    hass.states.async_set(window, "unavailable")
    await hass.async_block_till_done()
    assert controller.status["office"]["fault"]
    assert controller.status["office"]["wait_until"] is None
    hass.states.async_set(window, "off")
    await hass.async_block_till_done()
    assert controller.status["office"]["wait_until"] is None
    assert not controller.status["office"]["fault"]
    assert not orders(journal)
    # The intermediate outage prevents treating this as a known brief opening.
    hass.states.async_set(window, "on")
    hass.states.async_set(window, "unavailable")
    hass.states.async_set(window, "off")
    await hass.async_block_till_done()
    assert controller.status["office"]["wait_until"] == (
        hass.states.get(window).last_changed.timestamp() + 120
    )
    assert not orders(journal)


@pytest.mark.asyncio
async def test_window_orders_only_after_a_confirmed_transition(
    rig, config, monkeypatch
):
    hass, journal, start, _ = rig
    window = "binary_sensor.window"
    config["rooms"][0]["contacts"] = [window]
    valve(hass, temperature=20.5)
    hass.states.async_set(window, "off")
    begin = now = dt_util.now()
    monkeypatch.setattr(dt_util, "now", lambda: now)
    controller = await start()

    async def check(second, reading=None):
        nonlocal now
        now = begin + timedelta(seconds=second)
        if reading:
            hass.states.async_set(window, reading, timestamp=now.timestamp())
            await hass.async_block_till_done()
        await controller.async_recalculate()
        return controller.status["office"]

    assert (await check(1, "on"))["target"] == 20.5
    assert (await check(120, "off"))["wait_until"] is None
    assert (await check(121))["contact"] is None
    await check(130, "on")
    assert (await check(249))["target"] == 20.5
    assert not orders(journal)
    assert (await check(250))["target"] == "off"
    assert orders(journal) == ["set_hvac_mode"]
    hass.states.async_set(
        "climate.office", "off", hass.states.get("climate.office").attributes
    )
    await hass.async_block_till_done()
    assert (await check(251, "off"))["target"] == "off"
    assert (await check(370))["command"] is None
    assert orders(journal) == ["set_hvac_mode"]
    assert (await check(371))["target"] == 20.5
    assert orders(journal) == ["set_hvac_mode", "set_temperature"]


@pytest.mark.asyncio
async def test_valve_and_closed_contact_recover_together(rig, config):
    hass, journal, start, _ = rig
    window = "binary_sensor.window"
    config["rooms"][0]["contacts"] = [window]
    valve(hass, temperature=20.5)
    hass.states.async_set(window, "off")
    controller = await start()
    hass.states.async_set("climate.office", "unavailable")
    hass.states.async_set(window, "unavailable")
    await hass.async_block_till_done()
    assert controller.status["office"]["fault"]
    valve(hass, temperature=20.5)
    hass.states.async_set(window, "off")
    await hass.async_block_till_done()
    status = controller.status["office"]
    assert (
        status["wait_until"]
        == hass.states.get("climate.office").last_changed.timestamp() + 30
    )
    assert status["contact"] is None and not status["fault"]
    assert status["target"] == 20.5 and not orders(journal)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "changes",
    [
        {"hvac_modes": ["cool", "off"]},
        {"max_temp": 20},
        {"supported_features": 0},
    ],
)
async def test_unsupported_target_never_sent(rig, changes):
    hass, journal, start, _ = rig
    valve(hass, **changes)
    controller = await start()
    assert orders(journal) == []
    assert controller.status["office"]["error"]


@pytest.mark.asyncio
async def test_import_never_enables_a_thermostat(rig, config):
    hass, journal, *_ = rig
    backup = export_yaml(config)
    assert await preview(hass, backup) == config
    assert not journal


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["heat", "off"])
async def test_invalid_reported_temperature_cannot_break_next_start(rig, config, mode):
    hass, journal, *_ = rig
    valve(hass, temperature=999)
    if mode == "off":
        hass.states.async_set(
            "climate.office", "off", hass.states.get("climate.office").attributes
        )
    manager = Manager(hass, "invalid_reading")
    manager.path.parent.mkdir(exist_ok=True)
    await manager.load()
    await manager.start()
    try:
        await manager.replace(0, config)
        await hass.async_block_till_done()
        restored = Manager(hass, "invalid_reading")
        await restored.load()
        assert restored.memory == manager.memory
        if mode == "heat":
            assert manager.ctrl.status["office"]["fault"] and not orders(journal)
        else:
            assert "intermediate" not in manager.memory["office"]
            assert orders(journal) == ["set_temperature"]
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_configuration_commands_are_admin_only(rig):
    hass, *_ = rig
    api.register(hass)
    visitor = SimpleNamespace(user=SimpleNamespace(is_admin=False))
    for action in (
        "save",
        "export",
        "import",
        "export_rule",
        "import_rule",
        "reset_learning",
        "recalculate_learning",
        "recalculate_all_learning",
    ):
        name = f"climate_manager/{action}"
        handler, _ = hass.data["websocket_api"][name]
        with pytest.raises(Unauthorized):
            handler(hass, visitor, {"type": name, "id": 1})


@pytest.mark.asyncio
@pytest.mark.parametrize("restart_temperature", [18, 5])
async def test_failed_activation_cannot_silently_enable_heating(
    rig, config, tmp_path, monkeypatch, restart_temperature
):
    """Simulate a full disk between the settings and first order journal writes."""
    hass, journal, *_ = rig
    (tmp_path / ".storage").mkdir(exist_ok=True)
    manager = Manager(hass, "review")
    await manager.load()
    await manager.start()
    try:
        real_save = manager_module.save_json
        writes = 0

        def fail_second_write(*args, **kwargs):
            nonlocal writes
            writes += 1
            if writes == 2:
                raise OSError("storage full")
            return real_save(*args, **kwargs)

        monkeypatch.setattr(manager_module, "save_json", fail_second_write)
        try:
            await manager.replace(manager.revision, config)
        except OSError:
            # A rejected edit must not switch to real control on the next boot.
            restored = Manager(hass, "review")
            await restored.load()
            assert not restored.config["rooms"]
        else:
            assert manager.ctrl.status["office"]["error"]
        await hass.async_block_till_done()
        assert not orders(journal)
        assert manager.active
    finally:
        await manager.stop()

    # Reopen the persisted settings after disk recovery. A 5 °C valve must
    # not defeat the activation interlock, even though it normally resumes Auto.
    monkeypatch.setattr(manager_module, "save_json", real_save)
    valve(hass, temperature=restart_temperature)
    restored = Manager(hass, "review")
    await restored.load()
    try:
        await restored.start()
        await hass.async_block_till_done()
        assert not orders(journal)
        assert not restored.config["rooms"] or restored.ctrl.status["office"]["manual"]
    finally:
        await restored.stop()


@pytest.mark.asyncio
async def test_renaming_room_preserves_min_duration(rig, config, tmp_path):
    """A harmless label edit must not restart or discard an active hold."""
    hass, journal, *_ = rig
    (tmp_path / ".storage").mkdir(exist_ok=True)
    valve(hass, temperature=20.5)
    config["common_rules"] = [
        {
            "nom": "Absence",
            "min_duration": 1,
            "targets": {"office": "away"},
            "conditions": [
                {
                    "condition": "state",
                    "entity_id": "input_select.house",
                    "state": "Absent",
                }
            ],
        }
    ]
    hass.states.async_set("input_select.house", "Présent")
    manager = Manager(hass, "review")
    await manager.load()
    await manager.start()
    try:
        await manager.replace(0, config)
        with pytest.raises(ValueError, match="ailleurs"):
            await manager.replace(0, config)
        hass.states.async_set("input_select.house", "Absent")
        await hass.async_block_till_done()
        assert orders(journal) == ["set_temperature"]
        due = manager.ctrl.planners["office"].common.hold
        hass.states.async_set("input_select.house", "Présent")
        await hass.async_block_till_done()
        renamed = deepcopy(config)
        renamed["rooms"][0]["name"] = "Atelier"
        renamed["rooms"][0]["profiles"]["away"].update(
            name="Sortie", icon="mdi:bike", color="#078567"
        )
        await manager.replace(manager.revision, renamed)
        await hass.async_block_till_done()
        assert orders(journal) == ["set_temperature"]
        assert manager.ctrl.planners["office"].common.hold == due
        assert manager.ctrl.status["office"]["profile_style"]["icon"] == "mdi:bike"
        assert manager.ctrl.status["office"]["target"] == 16
        assert manager.ctrl.status["office"]["error"] is None
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_drying_survives_valve_and_humidity_outage(rig, config, monkeypatch):
    hass, journal, start, _ = rig
    room = config["rooms"][0]
    room["profiles"]["home"]["temperature"] = 18.5
    room["rules"] = [
        {
            "nom": "Séchage",
            "minimum": True,
            "temperature": 19,
            "min_duration": 5,
            "conditions": [
                {
                    "condition": "numeric_state",
                    "entity_id": "sensor.humidity",
                    "above": 57,
                }
            ],
        }
    ]
    valve(hass, temperature=19)
    hass.states.async_set("sensor.humidity", "61")
    begin = now = dt_util.now()
    monkeypatch.setattr(dt_util, "now", lambda: now)
    controller = await start()
    hass.states.async_set("climate.office", "unavailable")
    hass.states.async_set("sensor.humidity", "unavailable")
    await hass.async_block_till_done()
    assert controller.status["office"]["target"] == 19
    assert controller.status["office"]["fault"]
    valve(hass, temperature=19)
    await hass.async_block_till_done()
    now = begin + timedelta(seconds=45)
    await controller.async_recalculate()
    assert controller.status["office"]["target"] == 19
    assert not controller.status["office"]["fault"]
    hass.states.async_set("sensor.humidity", "61")
    await hass.async_block_till_done()
    now = begin + timedelta(seconds=310)
    await controller.async_recalculate()
    assert not orders(journal)
    hass.states.async_set("sensor.humidity", "unavailable")
    await hass.async_block_till_done()
    assert orders(journal) == ["set_temperature"]
    assert journal[-1][1]["temperature"] == 18.5
    valve(hass, temperature=18.5)
    await hass.async_block_till_done()
    now += timedelta(minutes=5)
    await controller.async_recalculate()
    assert controller.status["office"]["target"] == 18.5
    assert orders(journal) == ["set_temperature"]
    assert not controller.status["office"]["fault"]


def two_rooms(hass, manager):
    rooms = setup_rooms(hass)[:2]
    for room in rooms:
        room["rules"] = []
    orders = []

    async def record(call):
        orders.append((call.data["entity_id"], call.data["temperature"]))

    hass.services.async_register("climate", "set_temperature", record)
    return {**manager.config, "rooms": rooms}, orders


async def rename_other_room(hass, manager):
    config = deepcopy(manager.config)
    config["rooms"][1]["name"] = "Chambre"
    await manager.replace(manager.revision, config)
    await hass.async_block_till_done()


@pytest.mark.asyncio
async def test_unrelated_save_preserves_the_minimum_deadline(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    config, orders = two_rooms(hass, manager)
    room = config["rooms"][0]
    valve, key = room["climate"], room["id"]
    room["rules"] = [
        {
            "nom": "Séchage",
            "temperature": 20,
            "minimum": True,
            "min_duration": 10,
            "conditions": [
                {
                    "condition": "numeric_state",
                    "entity_id": "sensor.humidity_0",
                    "above": 57,
                }
            ],
        }
    ]
    hass.states.async_set("sensor.humidity_0", "65")
    hass.states.async_set(
        valve, "heat", dict(hass.states.get(valve).attributes, temperature=20)
    )
    await manager.replace(0, config)
    await hass.async_block_till_done()
    due = manager.ctrl.planners[key].local.hold[1]
    hass.states.async_set("sensor.humidity_0", "unavailable")
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["target"] == 20
    assert not orders
    await rename_other_room(hass, manager)
    assert orders == []
    assert manager.ctrl.status[key]["target"] == 20
    # Evaluate either side of the original deadline without sleeping.
    planner = manager.ctrl.planners[key]
    for seconds, expected in ((-1, 20), (0, 18)):
        at = dt_util.utc_from_timestamp(due + seconds)
        assert planner.evaluate(at, hass.states.get)[0]["target"] == expected


@pytest.mark.asyncio
async def test_joint_idle_and_setpoint_echo_keeps_inertia(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    config, orders = two_rooms(hass, manager)
    room = config["rooms"][0]
    valve, key = room["climate"], room["id"]
    room["profiles"]["idle"]["temperature"] = 21
    attrs = dict(
        hass.states.get(valve).attributes,
        temperature=21,
        current_temperature=20.9,
        hvac_action="heating",
    )
    hass.states.async_set(valve, "heat", attrs)
    await manager.replace(0, config)
    await hass.async_block_till_done()
    model = manager.learning.models[key]
    assert model.heating
    await manager.set_temperature(key, "idle", 18)
    await hass.async_block_till_done()
    assert orders == [(valve, 18)]
    assert manager.ctrl.status[key]["pending"]
    hass.states.async_set(
        valve, "heat", dict(attrs, temperature=18, hvac_action="idle")
    )
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["actual"] == 18
    assert not manager.ctrl.status[key]["pending"]
    # Continue with timestamped readings, without a real thirty-minute wait.
    t = model.rest.start.time
    model.observe(Reading(t + 10 * MINUTE, 21.2, 18, False))
    model.observe(Reading(t + 31 * MINUTE, 21.1, 18, False))
    assert model.summary()["gain"] == pytest.approx(0.3)
    assert model.summary()["lag"] == 10
    assert model.summary()["overshoot"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "operation", ["replace", "rollback", "profile", "outdoor", "force", "pause", "mode"]
)
async def test_cancel_during_journal_write(
    rig, config, tmp_path, monkeypatch, operation
):
    """Cancellation waits for the real worker and any restore or activation."""
    hass, journal, *_ = rig
    (tmp_path / ".storage").mkdir(exist_ok=True)
    manager = Manager(hass, "cancel")
    await manager.load()
    await manager.start()
    release = threading.Event()
    started = asyncio.Event()
    original = manager_module.save_json
    loop = asyncio.get_running_loop()
    try:
        await manager.replace(0, config)
        await hass.async_block_till_done()
        old = manager.ctrl
        assert orders(journal) == ["set_temperature"]
        now = dt_util.now() + timedelta(seconds=3)
        monkeypatch.setattr(dt_util, "now", lambda: now)
        journal.clear()
        candidate = deepcopy(config)
        candidate["rooms"].append(
            dict(config["rooms"][0], id="new", name="Autre", climate="climate.new")
        )
        hass.states.async_set(
            "climate.new", "heat", dict(hass.states.get("climate.office").attributes)
        )

        def write(*args, **kwargs):
            if not release.is_set():
                loop.call_soon_threadsafe(started.set)
                assert release.wait(5)
                if operation == "rollback":
                    raise OSError("no space")
            original(*args, **kwargs)

        async def edit():
            async with manager.lock:
                match operation:
                    case "profile":
                        await manager.set_temperature("office", "home", 21)
                    case "outdoor":
                        await manager.replace(
                            1, dict(config, outdoor_temperature_sensor="sensor.air")
                        )
                    case "force":
                        await old.async_force("office", "night")
                    case "pause":
                        await old.async_enable(False)
                    case "mode":
                        await old.async_mode("office", True)
                    case _:
                        await manager.replace(1, candidate)

        monkeypatch.setattr(manager_module, "save_json", write)
        task = asyncio.create_task(edit())
        await asyncio.wait_for(started.wait(), 5)
        for _ in range(2):
            task.cancel()
            await asyncio.sleep(0)
            assert manager.lock.locked() and manager._writes.locked()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await hass.async_block_till_done()
        restored = Manager(hass, "cancel")
        await restored.load()
        assert manager.active and manager.ctrl._active
        assert restored.config == manager.config
        assert restored.memory == manager.memory
        assert restored.ctrl.enabled == manager.ctrl.enabled == (operation != "pause")
        assert (
            restored.ctrl.forced
            == manager.ctrl.forced
            == ({"office": "night"} if operation == "force" else {})
        )
        assert manager.ctrl.status["office"]["manual"] == (operation == "mode")
        assert (
            restored.revision
            == manager.revision
            == (2 if operation in ("replace", "profile", "outdoor") else 1)
        )
        assert len(manager.ctrl._listeners) == 2
        if old is not manager.ctrl:
            assert not old._active and not old._listeners
        if operation == "replace":
            assert manager.config == candidate
            assert "sent" in restored.memory["new"]
            assert (
                orders(journal) == ["set_temperature"]
                and journal[-1][1]["entity_id"] == "climate.new"
            )
        elif operation == "rollback":
            assert manager.config == config and not orders(journal)
    finally:
        release.set()
        await manager.stop()
