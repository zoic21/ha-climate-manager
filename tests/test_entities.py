"""Use HA's real device and entity registries and native service handlers."""

from copy import deepcopy
from datetime import timedelta
from math import exp
from unittest.mock import patch

import pytest
import pytest_asyncio
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from test_physics import train

from custom_components.climate_manager.const import OUTDOOR
from custom_components.climate_manager.physics import ComfortEstimate

GLOBAL = "switch.climate_manager_pilotage_global"
AUTO = "switch.climate_manager_bureau_suivi_automatique"
FORCE = "select.climate_manager_bureau_profil_force"
SOURCE = "sensor.climate_manager_bureau_origine_de_la_consigne"
TARGET = "sensor.climate_manager_bureau_consigne_calculee"
PENDING = "binary_sensor.climate_manager_bureau_confirmation_en_attente"
FAULT = "binary_sensor.climate_manager_bureau_defaut_de_pilotage"
TEMP = "number.climate_manager_bureau_temperature_confort"
RECALC = "button.climate_manager_bureau_recalculer_la_consigne"
ALL = "button.climate_manager_recalculer_toutes_les_consignes"


@pytest_asyncio.fixture
async def house(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    orders = []

    @callback
    def record(call):
        orders.append((call.data["entity_id"], call.data.get("temperature", "off")))

    for service in ("set_temperature", "set_hvac_mode"):
        hass.services.async_register("climate", service, record)

    async def call(entity, action, **data):
        await hass.services.async_call(
            entity.split(".")[0], action, {"entity_id": entity, **data}, blocking=True
        )
        await hass.async_block_till_done()

    rooms = []
    for key in ("bureau", "salon"):
        climate = "climate." + key
        hass.states.async_set(
            climate,
            "heat",
            {"temperature": 18, "hvac_modes": ["heat", "off"], "supported_features": 1},
        )
        rooms.append(
            {
                "id": key,
                "name": key.title(),
                "climate": climate,
                "contacts": [],
                "delay": 0,
                "rules": [],
                "strategy": "heating",
                "profiles": {
                    "home": {"name": "Confort", "temperature": 21, "tolerance": 0},
                    "idle": {"name": "Éco", "temperature": 18, "tolerance": 0},
                    "night": {"name": "Nuit", "temperature": 17, "tolerance": 0},
                    "away": {"name": "Absent", "temperature": 16, "tolerance": 0},
                },
                "plans": [
                    {
                        "name": "Standard",
                        "week": [
                            [{"start": 0, "end": 1440, "target": "idle"}]
                            for _ in range(7)
                        ],
                        "conditions": [],
                    }
                ],
            }
        )
    hass.states.async_set("binary_sensor.window", "off")
    rooms[0]["contacts"] = ["binary_sensor.window"]
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await hass.async_block_till_done()
    assert not orders
    return hass, entry, orders, call


@pytest.mark.asyncio
async def test_devices_and_profile_lifecycle(house):
    hass, entry, _, call = house
    manager = entry.runtime_data
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    parent = devices.async_get(entities.async_get(GLOBAL).device_id)
    bureau = devices.async_get(entities.async_get(AUTO).device_id)
    assert parent.name == "Climate Manager" and bureau.via_device_id == parent.id
    assert bureau.name == "Climate Manager Bureau"
    assert len(er.async_entries_for_device(entities, parent.id)) == 6
    assert len(er.async_entries_for_device(entities, bureau.id)) == 16
    assert len(er.async_entries_for_config_entry(entities, entry.entry_id)) == 38
    assert hass.states.get("sensor.climate_manager_pieces_pilotees").state == "2"
    assert hass.states.get(SOURCE).state == "schedule"
    assert hass.states.get("sensor.climate_manager_bureau_profil_actif").state == "idle"
    assert (
        hass.states.get("sensor.climate_manager_bureau_planning_actif").state
        == "Standard"
    )
    assert hass.states.get(TARGET).attributes["unit_of_measurement"] == "°C"
    assert hass.states.get(FORCE).state == "Auto"
    assert hass.states.get(TEMP).attributes["step"] == 0.5
    cfg = deepcopy(manager.config)
    room = cfg["rooms"][0]
    room["profiles"].update(
        {
            "Lecture": {"name": "Lecture", "temperature": 19, "tolerance": 0},
            "Auto": {"name": "Auto", "temperature": 18.5, "tolerance": 0},
        }
    )
    tomorrow = (dt_util.now().weekday() + 1) % 7
    room["plans"][0]["week"][tomorrow] = [{"start": 0, "end": 90, "target": 18}]
    await manager.replace(1, cfg)
    await hass.async_block_till_done()
    custom = "number.climate_manager_bureau_temperature_lecture"
    assert float(hass.states.get(custom).state) == 19
    assert (
        hass.states.get("sensor.climate_manager_bureau_prochain_changement").state
        != "unknown"
    )
    assert (
        float(hass.states.get("sensor.climate_manager_bureau_prochaine_consigne").state)
        == 18
    )
    assert "Profil · Auto" in hass.states.get(FORCE).attributes["options"]
    await call(FORCE, "select_option", option="Lecture")
    assert hass.states.get(FORCE).state == "Lecture"
    cfg = deepcopy(manager.config)
    room = cfg["rooms"][0]
    room["name"] = "Atelier"
    del room["profiles"]["Lecture"]
    await manager.replace(2, cfg)
    await hass.async_block_till_done()
    assert devices.async_get(bureau.id).name == "Climate Manager Atelier"
    assert not entities.async_get(custom)
    assert not hass.states.get(custom)
    assert hass.states.get(FORCE).state == "Auto"
    assert "Lecture" not in hass.states.get(FORCE).attributes["options"]
    assert not manager.ctrl.forced
    await manager.replace(3, {**cfg, "rooms": cfg["rooms"][1:]})
    await hass.async_block_till_done()
    assert not devices.async_get(bureau.id)
    assert not er.async_entries_for_device(entities, bureau.id)
    assert not hass.states.get(AUTO)
    assert hass.states.get(GLOBAL).state == "on"
    assert hass.states.get("sensor.climate_manager_pieces_pilotees").state == "1"
    assert hass.states.get("climate.bureau")


@pytest.mark.asyncio
async def test_commands_precedence_and_persistence(house):
    hass, entry, orders, call = house
    manager = entry.runtime_data
    await call(FORCE, "select_option", option="Confort")
    assert orders == [("climate.bureau", 21)]
    assert hass.states.get(SOURCE).state == "forced"
    attrs = hass.states.get(SOURCE).attributes
    assert attrs["strategy"] == "heating"
    assert attrs["command"] == {"hvac_mode": "heat", "temperature": 21}
    assert attrs["base_target"] == attrs["target"] == 21
    assert attrs["correction"] == 0 and attrs["correction_reason"] is None
    assert hass.states.get(PENDING).state == "on"
    assert float(hass.states.get(TARGET).state) == 21
    await call(TEMP, "set_value", value=20.5)
    assert manager.config["rooms"][0]["profiles"]["home"]["temperature"] == 20.5
    assert float(hass.states.get(TEMP).state) == 20.5
    assert orders[-1] == ("climate.bureau", 20.5)
    with pytest.raises(HomeAssistantError):
        await call(TEMP, "set_value", value=20.1)
    assert manager.revision == 2
    hass.states.async_set("binary_sensor.window", "on")
    await hass.async_block_till_done()
    assert hass.states.get(SOURCE).state == "window"
    assert hass.states.get(SOURCE).attributes["command"] == {"hvac_mode": "off"}
    assert hass.states.get(TARGET).state == "unknown"
    assert orders[-1] == ("climate.bureau", "off")
    await call(GLOBAL, "turn_off")
    assert hass.states.get(PENDING).state == "off"
    assert hass.states.get(SOURCE).state == "disabled"
    assert hass.states.get(SOURCE).attributes["command"] is None
    assert hass.states.get("sensor.climate_manager_pieces_pilotees").state == "0"
    orders.clear()
    hass.states.async_set("binary_sensor.window", "off")
    await call(ALL, "press")
    await call(RECALC, "press")
    assert not orders
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert not orders
    assert hass.states.get(GLOBAL).state == "off"
    assert hass.states.get(FORCE).state == "Confort"
    assert float(hass.states.get(TEMP).state) == 20.5
    await call(GLOBAL, "turn_on")
    assert orders == [("climate.bureau", 20.5)]
    await call(AUTO, "turn_off")
    assert hass.states.get(SOURCE).state == "manual"
    assert hass.states.get("sensor.climate_manager_pieces_en_manuel").state == "1"
    await call(FORCE, "select_option", option="Nuit")
    await call(RECALC, "press")
    await call(ALL, "press")
    assert len(orders) == 2 and orders[-1] == ("climate.bureau", 17)
    assert hass.states.get(AUTO).state == "on"
    await call(AUTO, "turn_off")
    await call(AUTO, "turn_on")
    assert orders[-1] == ("climate.bureau", 17)
    await call(FORCE, "select_option", option="Auto")
    assert hass.states.get(SOURCE).state == "schedule"
    assert float(hass.states.get(TARGET).state) == 18


@pytest.mark.asyncio
async def test_recalculate_scope_faults_and_storage_failure(house):
    hass, entry, orders, call = house
    ctrl = entry.runtime_data.ctrl
    with patch.object(ctrl, "_refresh", wraps=ctrl._refresh) as refresh:
        await call(RECALC, "press")
        refresh.assert_awaited_once_with("bureau")
        refresh.reset_mock()
        await call(ALL, "press")
        assert [c.args for c in refresh.await_args_list] == [("bureau",), ("salon",)]
    hass.states.async_set("climate.salon", "unavailable")
    await hass.async_block_till_done()
    assert hass.states.get("sensor.climate_manager_pieces_en_erreur").state == "1"
    assert (
        hass.states.get("binary_sensor.climate_manager_defaut_de_pilotage").state
        == "on"
    )
    fault = hass.states.get("binary_sensor.climate_manager_salon_defaut_de_pilotage")
    assert fault.attributes["error"]
    assert fault.attributes["error_code"] == "thermostat_unavailable"
    assert hass.states.get(FAULT).attributes["error_code"] is None
    with patch.object(ctrl, "save", side_effect=OSError("disk")):
        with pytest.raises(HomeAssistantError):
            await call(FORCE, "select_option", option="Confort")
        with pytest.raises(HomeAssistantError):
            await call(GLOBAL, "turn_off")
    assert not ctrl.forced and ctrl.enabled and not orders
    assert hass.states.get(GLOBAL).state == "on"
    assert hass.states.get(FORCE).state == "Auto"


@pytest.mark.asyncio
async def test_unconfirmed_code_is_per_room_and_survives_retries(house, monkeypatch):
    hass, entry, _, call = house
    ctrl = entry.runtime_data.ctrl
    start = now = dt_util.now() + timedelta(days=1)
    monkeypatch.setattr(dt_util, "now", lambda: now)

    def check(code):
        assert ctrl.status["bureau"]["error_code"] == code
        assert hass.states.get(SOURCE).attributes["error_code"] == code
        assert hass.states.get(FAULT).attributes["error_code"] == code
        assert hass.states.get(FAULT).state == ("on" if code else "off")

    await call(FORCE, "select_option", option="Confort")
    check(None)
    for seconds in (30, 90, 119, 120, 180, 300, 600, 900):
        now = start + timedelta(seconds=seconds)
        await call(RECALC, "press")
        check("command_unconfirmed" if seconds >= 120 else None)
    source = hass.states.get(SOURCE).attributes
    assert source["error"] == "Ordre non confirmé après 120 s"
    assert (source["target"], source["actual"]) == (21, 18)
    assert (
        hass.states.get("binary_sensor.climate_manager_salon_defaut_de_pilotage").state
        == "off"
    )
    now = start + timedelta(seconds=1500)
    with patch.object(ctrl, "_dispatch", side_effect=HomeAssistantError("offline")):
        await call(RECALC, "press")
    check("command_unconfirmed")
    assert hass.states.get(FAULT).attributes["error"] == "Échec de transmission"
    attrs = hass.states.get("climate.bureau").attributes
    hass.states.async_set("climate.bureau", "heat", dict(attrs, temperature=21))
    await hass.async_block_till_done()
    check(None)
    assert hass.states.get(SOURCE).attributes["error"] is None


@pytest.mark.asyncio
async def test_stabilization_is_not_a_fault_and_echo_clears_wait(house):
    hass, entry, _, call = house
    manager = entry.runtime_data
    await call(FORCE, "select_option", option="Confort")
    assert hass.states.get(PENDING).state == "on"
    attrs = hass.states.get("climate.bureau").attributes
    hass.states.async_set("climate.bureau", "heat", {**attrs, "temperature": 21})
    await hass.async_block_till_done()
    assert hass.states.get(PENDING).state == "off"
    assert "sent" in manager.memory["bureau"]
    cfg = deepcopy(manager.config)
    cfg["rooms"][0]["delay"] = 2
    await manager.replace(1, cfg)
    hass.states.async_set("binary_sensor.window", "on")
    await hass.async_block_till_done()
    assert manager.ctrl.status["bureau"]["error"]
    source = hass.states.get(SOURCE)
    assert source.state == "forced"
    assert source.attributes["error_code"] is None
    assert hass.states.get(FAULT).attributes["error_code"] is None
    assert source.attributes["contact"] == "Ouverture · binary_sensor.window"
    assert source.attributes["command"] is None
    assert float(hass.states.get(TARGET).state) == 21
    assert hass.states.get("sensor.climate_manager_pieces_en_erreur").state == "0"
    assert (
        hass.states.get("binary_sensor.climate_manager_bureau_defaut_de_pilotage").state
        == "off"
    )


@pytest.mark.asyncio
async def test_temperature_is_local_and_transactional(house):
    hass, entry, orders, call = house
    manager = entry.runtime_data
    ctrl = manager.ctrl
    with patch.object(ctrl, "_refresh", wraps=ctrl._refresh) as refresh:
        await call(TEMP, "set_value", value=20)
        refresh.assert_awaited_once_with("bureau")
    assert manager.ctrl is ctrl
    assert not orders
    with (
        patch.object(manager, "persist", side_effect=OSError("disk")),
        pytest.raises(HomeAssistantError),
    ):
        await call(TEMP, "set_value", value=22)
    assert manager.config["rooms"][0]["profiles"]["home"]["temperature"] == 20
    assert manager.revision == 2
    assert float(hass.states.get(TEMP).state) == 20


@pytest.mark.asyncio
async def test_paused_reassignment_clears_old_force_without_false_fault(house):
    hass, entry, orders, call = house
    manager = entry.runtime_data
    await call(GLOBAL, "turn_off")
    await call(FORCE, "select_option", option="Nuit")
    old = hass.states.get("climate.bureau")
    hass.states.async_set("climate.new", "heat", {**old.attributes, "temperature": 22})
    cfg = deepcopy(manager.config)
    cfg["rooms"][0]["climate"] = "climate.new"
    with patch.object(manager, "_publish", wraps=manager._publish) as publish:
        await manager.replace(1, cfg)
        await hass.async_block_till_done()
        publish.assert_called_once()
    assert hass.states.get(FORCE).state == "Auto"
    assert hass.states.get(GLOBAL).state == "off"
    assert not orders
    await call(GLOBAL, "turn_on")
    assert orders == [("climate.new", 18)]


@pytest.mark.asyncio
async def test_rename_keeps_entity_and_override(house):
    hass, entry, _, call = house
    manager = entry.runtime_data
    registry = er.async_get(hass)
    uid = registry.async_get(TEMP).unique_id
    await call(FORCE, "select_option", option="Confort")
    config = deepcopy(manager.config)
    config["rooms"][0]["profiles"]["home"]["name"] = "Télétravail"
    await manager.replace(manager.revision, config)
    await hass.async_block_till_done()
    assert registry.async_get(TEMP).unique_id == uid
    assert registry.async_get(TEMP).original_name == "Température Télétravail"
    assert hass.states.get(TEMP).name.endswith("Température Télétravail")
    assert hass.states.get(FORCE).state == "Télétravail"
    assert "Confort" not in hass.states.get(FORCE).attributes["options"]
    assert hass.states.get(SOURCE).attributes["profile_name"] == "Télétravail"
    assert hass.states.get(SOURCE).attributes["profile"] == "home"
    await call(TEMP, "set_value", value=22)
    assert manager.config["rooms"][0]["profiles"]["home"]["temperature"] == 22


@pytest.mark.asyncio
async def test_slow_heating_is_independent_of_control_faults(house):
    from test_learning import rise

    from custom_components.climate_manager.thermal import DAY, MINUTE, Reading

    hass, entry, orders, call = house
    learning = entry.runtime_data.learning
    model = learning.models["bureau"]
    model.interrupt()
    for day in range(5):
        rise(model, day)
    entity = "binary_sensor.climate_manager_bureau_chauffe_insuffisante"
    assert hass.states.get(entity).state == "off"
    for t in (0, 35):
        model.observe(Reading(6 * DAY + t * MINUTE, 18, 20, True))
    learning.changed()
    await hass.async_block_till_done()
    assert hass.states.get(entity).state == "on"
    assert hass.states.get(entity).attributes["reason"] == "slow"
    assert (
        hass.states.get("binary_sensor.climate_manager_bureau_defaut_de_pilotage").state
        == "off"
    )
    await call(AUTO, "turn_off")
    assert hass.states.get(entity).state == "off"
    assert not orders


@pytest.mark.asyncio
async def test_record_planned_temperature_even_while_forced(house):
    hass, entry, orders, call = house
    manager = entry.runtime_data
    await call(FORCE, "select_option", option="Confort")
    assert hass.states.get(SOURCE).attributes["analysis"]["planned"] == 18
    await manager.set_temperature("bureau", "idle", 19)
    await hass.async_block_till_done()
    source = hass.states.get(SOURCE)
    assert source.state == "forced" and source.attributes["target"] == 21
    assert source.attributes["analysis"]["planned"] == 19
    assert orders == [("climate.bureau", 21)]


@pytest.mark.asyncio
async def test_comfort_range_and_live_correction(house, monkeypatch):
    hass, entry, orders, call = house
    manager = entry.runtime_data
    cfg = deepcopy(manager.config)
    cfg["rooms"][0]["profiles"]["home"]["tolerance"] = 1
    cfg[OUTDOOR] = "sensor.outside"
    hass.states.async_set("sensor.outside", "-5", {"unit_of_measurement": "°C"})
    await manager.replace(1, cfg)
    await hass.async_block_till_done()
    bounds = hass.states.get(TEMP).attributes
    assert (bounds["min"], bounds["max"]) == (11, 24)
    model = manager.learning
    model.models["bureau"] = train()
    start = now = dt_util.now()
    monkeypatch.setattr(dt_util, "now", lambda: now)
    await call(FORCE, "select_option", option="Confort")
    initial = hass.states.get(SOURCE).attributes
    assert initial["correction"] == 0
    trace = initial["analysis"]["adjustment"]
    assert trace["reason"] == "confirm"
    assert trace["cold"] == trace["net"] > trace["threshold"]
    assert trace["solar_status"] == "missing"
    device = hass.states.get("climate.bureau")
    hass.states.async_set(
        "climate.bureau", "heat", dict(device.attributes, temperature=21)
    )
    await hass.async_block_till_done()
    for minute in (5, 10, 15):
        now = start + timedelta(minutes=minute)
        await manager.ctrl.async_recalculate("bureau")
        await hass.async_block_till_done()
        if minute < 15:
            current = hass.states.get(SOURCE).attributes
            assert current["analysis"]["adjustment"]["wait_minutes"] == 15 - minute
            assert current["target"] == 21
    assert orders == [("climate.bureau", 21), ("climate.bureau", 21.5)]
    attrs = hass.states.get(SOURCE).attributes
    assert (attrs["base_target"], attrs["target"], attrs["tolerance"]) == (21, 21.5, 1)
    assert (attrs["correction"], attrs["correction_reason"]) == (0.5, "Froid extérieur")
    assert attrs["analysis"]["adjustment"]["reason"] == "applied"
    assert trace["reason"] == "confirm"
    # Editing tomorrow's night profile must not undo today's comfort adjustment.
    hass.states.async_set(
        "climate.bureau", "heat", dict(device.attributes, temperature=21.5)
    )
    await hass.async_block_till_done()
    cfg = deepcopy(manager.config)
    cfg["rooms"][0]["profiles"]["night"]["temperature"] = 17.5
    await manager.replace(manager.revision, cfg)
    await hass.async_block_till_done()
    assert hass.states.get(SOURCE).attributes["target"] == 21.5
    assert len(orders) == 2
    await call(TEMP, "set_value", value=20.5)
    assert orders[-1] == ("climate.bureau", 20.5)
    assert hass.states.get(SOURCE).attributes["correction"] == 0
    hass.states.async_set("sensor.outside", "15", {"unit_of_measurement": "°C"})
    t = now.timestamp() + 1800

    assert model._comfort_outdoor(t) == pytest.approx(-5 + 20 * (1 - exp(-0.25)))
    assert model._comfort_outdoor(t + 3600) is None


@pytest.mark.asyncio
async def test_weather_does_not_end_manual_hold(house, monkeypatch):
    hass, entry, orders, call = house
    manager = entry.runtime_data
    cfg = deepcopy(manager.config)
    cfg["rooms"][0]["profiles"]["idle"]["tolerance"] = 0.5
    await manager.replace(1, cfg)
    await hass.async_block_till_done()
    start = now = dt_util.now()
    monkeypatch.setattr(dt_util, "now", lambda: now)
    monkeypatch.setattr(
        manager.learning, "comfort_estimate", lambda *_: ComfortEstimate(cold=1)
    )
    device = hass.states.get("climate.bureau")
    hass.states.async_set(
        "climate.bureau", "heat", dict(device.attributes, temperature=19)
    )
    await hass.async_block_till_done()
    for minute in range(5, 65, 5):
        now = start + timedelta(minutes=minute)
        await manager.ctrl.async_recalculate("bureau")
        assert manager.ctrl.status["bureau"]["manual"]
    assert not orders
    await call(AUTO, "turn_on")
    assert orders == [("climate.bureau", 18)]
