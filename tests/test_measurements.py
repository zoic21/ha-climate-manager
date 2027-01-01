"""HA ambient temperature, expiry and independent external valve inputs."""

import asyncio
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from benchmark_conditions import room, setup_rooms
from homeassistant.components.number import (
    DATA_COMPONENT,
    NumberDeviceClass,
    NumberEntity,
)
from homeassistant.const import EVENT_CALL_SERVICE, UnitOfTemperature
from homeassistant.core import State, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.climate_manager import measurements
from custom_components.climate_manager.api import _panel_state
from custom_components.climate_manager.config_yaml import _parse, export_yaml
from custom_components.climate_manager.measurements import measure, valve_value
from custom_components.climate_manager.references import _fields
from custom_components.climate_manager.validation import validate

PROBES = ["sensor.wall", "sensor.table", "sensor.desk"]
VALVES = ["number.left", "number.right"]
AIR = {"unit_of_measurement": "°C", "device_class": "temperature"}
TRV = {**AIR, "min": 0, "max": 99.9, "step": 0.1}


class ExternalInput(NumberEntity):
    """ZHA SONOFF TRV-ZBT external_temperature_sensor_value, attribute 0x600D."""

    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_device_class = NumberDeviceClass.TEMPERATURE
    _attr_native_min_value = 0
    _attr_native_max_value = 99.9
    _attr_native_step = 0.1
    _attr_native_value = None
    _attr_should_poll = False

    def __init__(self, entity):
        self.entity_id = entity
        self.values = []
        self.changed = asyncio.Event()
        self.fail = False

    async def async_set_native_value(self, value):
        if self.fail:
            raise HomeAssistantError("Zigbee timeout")
        self.values.append(value)
        self.changed.set()
        self._attr_native_value = value
        self.async_write_ha_state()


async def setup(hass, entry, **options):
    r = setup_rooms(hass)[0]
    r.update(
        rules=[],
        temperature_sensors=PROBES,
        send_temperature=True,
        temperature_outputs=VALVES,
    )
    r.update(options)
    valves = [ExternalInput(entity) for entity in VALVES]
    await hass.data[DATA_COMPONENT].async_add_entities(valves)
    manager = entry.runtime_data
    await manager.replace(0, {**manager.config, "rooms": [r]})
    await hass.async_block_till_done()
    sensors = manager.snapshot()["analysis"][r["id"]]
    return (*valves, sensors["ambient_sensor"], sensors["measurement_fault"])


@pytest.mark.asyncio
async def test_two_valves_loss_expiry_reports_and_restart(climate_server):
    hass, entry, _ = climate_server
    for entity, value in zip(PROBES, [19, 20, 21], strict=True):
        hass.states.async_set(entity, str(value), AIR)
    left, right, ambient, fault = await setup(hass, entry, temperature_max_age=1)
    manager = entry.runtime_data
    assert left.values == right.values == [20]
    assert float(hass.states.get(ambient).state) == 20
    assert hass.states.get(fault).state == "off"
    assert manager.learning.models["room_0"].previous.air == 20
    await manager.ctrl.async_mode("room_0", True)
    calls = []

    @callback
    def track(event):
        if event.data["domain"] in ("select", "climate", "switch", "number"):
            calls.append((event.data["domain"], event.data["service"]))

    hass.bus.async_listen(EVENT_CALL_SERVICE, track)
    right.changed.clear()
    # An identical report updates last_reported. Only the timer can fire next.
    hass.states.async_set(
        PROBES[0], "19", AIR, timestamp=dt_util.utcnow().timestamp() - 59.8
    )
    await asyncio.wait_for(right.changed.wait(), 5)
    await hass.async_block_till_done()
    assert right.values[-1] == 20.5
    assert hass.states.get(fault).attributes["excluded_sensors"] == {
        PROBES[0]: "Mesure trop ancienne"
    }
    assert hass.states.get(fault).state == "off"
    for entity, value in [(PROBES[2], "unavailable"), (PROBES[0], "19")]:
        hass.states.async_set(entity, value, AIR)
        await hass.async_block_till_done()
    assert left.values == right.values == [20, 20.5, 20, 19.5]
    for entity in PROBES:
        hass.states.async_set(entity, "unavailable", AIR)
    await hass.async_block_till_done()
    assert hass.states.get(ambient).state == "unavailable"
    assert hass.states.get(fault).attributes["error_code"] == "no_valid_temperature"
    assert set(hass.states.get(fault).attributes["excluded_sensors"]) == set(PROBES)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(ambient).state == "unavailable"
    assert hass.states.get(fault).state == "on"
    assert left.values == right.values == [20, 20.5, 20, 19.5]
    hass.states.async_set(PROBES[1], "19.5", AIR)
    await hass.async_block_till_done()
    assert left.values == right.values == [20, 20.5, 20, 19.5, 19.5]
    assert hass.states.get(fault).state == "off"
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert left.values == right.values == [20, 20.5, 20, 19.5, 19.5, 19.5]
    assert entry.runtime_data.memory["room_0"]["manual"]
    assert set(calls) == {("number", "set_value")}


@pytest.mark.asyncio
async def test_reminders_rounding_failures_and_reconnect(climate_server, monkeypatch):
    hass, entry, _ = climate_server
    now = dt_util.utcnow()
    monkeypatch.setattr(measurements, "dt_util", SimpleNamespace(utcnow=lambda: now))
    hass.states.async_set(PROBES[0], "20.05", AIR, timestamp=now.timestamp())
    left, right, ambient, fault = await setup(hass, entry, temperature_max_age=65)
    left._attr_native_step = 0.5
    left.async_write_ha_state()
    await hass.async_block_till_done()
    assert left.values == [20.1, 20] and right.values == [20.1]
    manager = entry.runtime_data
    sync = manager.temperatures["room_0"]
    for minute in [29, 1]:
        now += timedelta(minutes=minute)
        sync.refresh()
        await hass.async_block_till_done()
    assert left.values == [20.1, 20, 20] and right.values == [20.1, 20.1]
    left.fail = True
    hass.states.async_set(PROBES[0], "20.36", AIR, timestamp=now.timestamp())
    await hass.async_block_till_done()
    assert right.values[-1] == 20.4
    assert hass.states.get(fault).attributes["valve_errors"] == {
        "number.left": "Échec de transmission"
    }
    assert not manager.ctrl.status["room_0"]["manual"]
    assert manager.ctrl.status["room_0"]["target"] == 18
    assert not manager.ctrl.status["room_0"]["fault"]
    left.fail = False
    now += timedelta(minutes=1)
    sync.refresh()
    await hass.async_block_till_done()
    assert left.values[-1] == 20.5 and hass.states.get(fault).state == "off"
    left._attr_available = False
    left.async_write_ha_state()
    await hass.async_block_till_done()
    assert hass.states.get(fault).state == "on"
    left._attr_available = True
    left.async_write_ha_state()
    await hass.async_block_till_done()
    assert left.values[-2:] == [20.5, 20.5] and right.values == [20.1, 20.1, 20.4]
    now += timedelta(minutes=65)
    sync.refresh()
    await hass.async_block_till_done()
    assert hass.states.get(ambient).state == "unavailable" and sync.timer is None
    assert len(left.values) == 5 and len(right.values) == 3
    # A report with the same state and attributes must wake the expired room.
    hass.states.async_set(PROBES[0], "20.36", AIR, timestamp=now.timestamp())
    await hass.async_block_till_done()
    assert len(left.values) == 6 and len(right.values) == 4
    assert hass.states.get(fault).state == "off"
    await manager.ctrl.async_enable(False)
    hass.states.async_set(PROBES[0], "21", AIR, timestamp=now.timestamp())
    await hass.async_block_till_done()
    assert len(right.values) == 4 and float(hass.states.get(ambient).state) == 21
    await manager.ctrl.async_enable(True)
    await hass.async_block_till_done()
    assert right.values[-1] == left.values[-1] == 21


@pytest.mark.asyncio
async def test_settings_permissions_and_removal(climate_server):
    hass, entry, _ = climate_server
    hass.states.async_set(PROBES[0], "20", AIR)
    left, right, ambient, fault = await setup(hass, entry, send_temperature=False)
    m = entry.runtime_data
    assert not left.values and not right.values
    assert _parse(export_yaml(m.config)) == m.config
    fields = _fields(m.config)
    assert fields[("rooms", 0, "temperature_outputs", 1)][1] == VALVES[1]
    assert fields[("rooms", 0, "temperature_sensors", 2)][1] == PROBES[2]
    user = SimpleNamespace(
        is_admin=False,
        permissions=SimpleNamespace(
            check_entity=lambda entity, policy: entity != PROBES[1]
        ),
    )
    assert ambient not in str(_panel_state(m, user))
    user.permissions.check_entity = lambda *_: True
    card = _panel_state(m, user)["rooms"][0]
    assert card["ambient_sensor"] == ambient and "temperature_outputs" not in card
    cfg = deepcopy(m.config)
    cfg["rooms"][0].update(
        send_temperature=True,
        temperature_outputs=["number.climate_manager_bureau_0_temperature_confort"],
    )
    with pytest.raises(ValueError, match="externes"):
        await m.replace(m.revision, cfg)
    cfg["rooms"][0].update(temperature_outputs=VALVES, temperature_sensors=[ambient])
    with pytest.raises(ValueError, match="externes"):
        await m.replace(m.revision, cfg)
    await m.replace(m.revision, {**m.config, "rooms": []})
    await hass.async_block_till_done()
    assert not m.temperatures
    assert not hass.states.get(ambient) and not hass.states.get(fault)


def test_units_invalid_measurements_and_grid():
    inputs = {}
    for i, (value, unit) in enumerate(
        [
            (19, "°C"),
            (68, "°F"),
            (294.15, "K"),
            ("nan", "°C"),
            ("unknown", "°C"),
            (18, "%"),
            ("x", "°C"),
            ("inf", "°C"),
        ]
    ):
        key = f"sensor.t{i}"
        inputs[key] = State(key, str(value), {"unit_of_measurement": unit})
    reading = measure(
        {"temperature_sensors": list(inputs)}, inputs.get, dt_util.utcnow().timestamp()
    )
    assert reading.value == 20 and len(reading.excluded) == 5
    for change in (
        {"step": 0},
        {"max": 19},
        {"unit_of_measurement": "°F"},
        {"min": 21},
    ):
        with pytest.raises(ValueError):
            valve_value(State("number.left", "10", TRV | change), 20)
    assert (
        valve_value(State("number.left", "10", TRV | {"min": 0.1, "step": 0.5}), 19.85)
        == 20.1
    )


@pytest.mark.parametrize(
    "bad",
    [
        {"temperature_sensor": "sensor.also"},
        {"temperature_sensors": PROBES * 2},
        {"temperature_sensors": []},
        {"temperature_outputs": ["select.source"]},
        {"temperature_outputs": VALVES * 2},
        {"temperature_max_age": 0},
        {"temperature_max_age": True},
        {"send_temperature": "yes"},
        {"humidity_sensor": PROBES[-1]},
    ],
)
def test_bad_configuration(bad):
    r = dict(
        room(0),
        temperature_sensors=PROBES,
        send_temperature=True,
        temperature_outputs=VALVES,
    )
    with pytest.raises(ValueError):
        validate({"rooms": [r | bad], "common_rules": []})


def test_two_rooms_cannot_write_to_the_same_input():
    r = dict(
        room(0),
        temperature_sensors=PROBES,
        send_temperature=True,
        temperature_outputs=VALVES,
    )
    with pytest.raises(ValueError, match="appartient"):
        validate(
            {
                "rooms": [r, dict(r, id="other", climate="climate.other")],
                "common_rules": [],
            }
        )


@pytest.mark.asyncio
async def test_real_startup_and_unrelated_edits(climate_server, monkeypatch):
    from homeassistant.const import EVENT_HOMEASSISTANT_STARTED
    from homeassistant.core import CoreState

    hass, entry, _ = climate_server
    hass.states.async_set(PROBES[0], "17", AIR)
    with monkeypatch.context() as patch:
        patch.setattr(hass, "state", CoreState.starting)
        left, right, ambient, _ = await setup(hass, entry)
        hass.states.async_set(PROBES[0], "18", AIR)
        await hass.async_block_till_done()
        assert not left.values and not right.values
    hass.bus.async_fire(EVENT_HOMEASSISTANT_STARTED)
    await hass.async_block_till_done()
    assert left.values == right.values == [18]
    manager = entry.runtime_data
    before = manager.learning.models["room_0"]
    cfg = deepcopy(manager.config)
    cfg["rooms"][0].update(name="Salon", temperature_sensors=list(reversed(PROBES)))
    await manager.replace(manager.revision, cfg)
    await hass.async_block_till_done()
    assert left.values == right.values == [18]
    assert manager.learning.models["room_0"] is before
    assert float(hass.states.get(ambient).state) == 18
    hass.states.async_set(PROBES[0], "18.03", AIR)
    await hass.async_block_till_done()
    assert left.values == right.values == [18]
    assert float(hass.states.get(ambient).state) == 18.03


@pytest.mark.asyncio
async def test_slow_valve_and_loss_before_dispatch(climate_server, monkeypatch):
    hass, entry, _ = climate_server
    left, right, ambient, fault = await setup(hass, entry)
    waiting = asyncio.Event()
    release = asyncio.Event()
    send = left.async_set_native_value

    async def delayed(value):
        waiting.set()
        await release.wait()
        await send(value)

    monkeypatch.setattr(left, "async_set_native_value", delayed)
    # Both tasks are queued, but no stale call may start after loss.
    hass.states.async_set(PROBES[0], "18", AIR)
    hass.states.async_set(PROBES[0], "unknown", AIR)
    await hass.async_block_till_done()
    assert not left.values and not right.values
    hass.states.async_set(PROBES[0], "19", AIR)
    try:
        await asyncio.wait_for(waiting.wait(), 5)
        await asyncio.wait_for(right.changed.wait(), 5)
        right.changed.clear()
        hass.states.async_set(PROBES[0], "20", AIR)
        await asyncio.wait_for(right.changed.wait(), 5)
        assert not left.values and right.values == [19, 20]
        hass.states.async_set(PROBES[0], "unavailable", AIR)
    finally:
        release.set()
    await hass.async_block_till_done()
    assert left.values == [19] and hass.states.get(ambient).state == "unavailable"
    assert hass.states.get(fault).state == "on"
    hass.states.async_set(PROBES[0], "20", AIR)
    await hass.async_block_till_done()
    assert left.values == [19, 20] and right.values == [19, 20, 20]


@pytest.mark.asyncio
async def test_enabling_transmission_keeps_running_rule(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    r.update(temperature_sensor=PROBES[0])
    r["rules"][1]["min_duration"] = 30
    hass.states.async_set(PROBES[0], "19.5", AIR)
    hass.states.async_set(
        r["climate"],
        "heat",
        dict(hass.states.get(r["climate"]).attributes, temperature=19),
    )
    valve = ExternalInput(VALVES[0])
    await hass.data[DATA_COMPONENT].async_add_entities([valve])
    await manager.replace(0, {**manager.config, "rooms": [r]})
    await hass.async_block_till_done()
    hold = manager.ctrl.planners[r["id"]].local.hold
    assert hold and not valve.values
    hass.states.async_set("sensor.humidity_0", "40")
    await hass.async_block_till_done()
    cfg = deepcopy(manager.config)
    cfg["rooms"][0].update(send_temperature=True, temperature_outputs=[valve.entity_id])
    await manager.replace(manager.revision, cfg)
    await hass.async_block_till_done()
    assert manager.ctrl.planners[r["id"]].local.hold == hold
    assert manager.ctrl.status[r["id"]]["target"] == 19
    assert valve.values == [19.5]
