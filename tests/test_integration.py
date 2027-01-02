"""Exercise an isolated HA Core entry, permissions, commands and YAML backups."""

import asyncio
from types import SimpleNamespace
from urllib.parse import urljoin

import aiohttp
import pytest
import yaml
from benchmark_conditions import room, setup_rooms
from homeassistant.components import frontend
from homeassistant.core import Context
from homeassistant.exceptions import Unauthorized
from homeassistant.loader import async_get_integration

from custom_components.climate_manager import _SCRIPTS, _panel_name
from custom_components.climate_manager.config_yaml import MAX_BYTES, _parse


async def request(hass, action, *, user=None, **kwargs):
    msg = {"id": 1, "type": "climate_manager/" + action, **kwargs}
    result = asyncio.get_running_loop().create_future()
    conn = SimpleNamespace(
        user=user or SimpleNamespace(is_admin=True),
        context=lambda _: Context(user_id="tester"),
        async_handle_exception=lambda _, error: result.set_exception(error),
        send_result=lambda _, value: result.set_result(value),
        send_error=lambda _, code, error: result.set_exception(
            ValueError(f"{code}: {error}")
        ),
    )
    handler, schema = hass.data["websocket_api"][msg["type"]]
    handler(hass, conn, schema(msg) if schema else msg)
    return await asyncio.wait_for(result, 10)


@pytest.mark.asyncio
async def test_overview_permissions(climate_server):
    """Keep the editor, hidden rooms and private sensor references out of all replies."""
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    office, other = rooms
    other["manual_duration"] = 30
    other["rules"] = []
    other["profiles"]["idle"].update(tolerance=0.5, icon="mdi:leaf")
    office.update(
        temperature_sensor="sensor.wall",
        humidity_sensor="sensor.private",
        contacts=["binary_sensor.private"],
    )
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await hass.async_block_till_done()
    readable = {office["climate"], "sensor.wall"}
    user = SimpleNamespace(
        is_admin=False,
        permissions=SimpleNamespace(
            check_entity=lambda entity, policy: entity in readable
        ),
    )
    result = await request(hass, "get", user=user)
    assert set(result) == {"version", "revision", "startup_until", "rooms", "status"}
    assert set(result["status"]) == {office["id"]}
    assert "private" not in str(result)
    assert result["status"][office["id"]]["error_code"] == "contact_unavailable"
    assert result["status"][office["id"]]["error"] == "Contact indisponible"
    assert "command" not in result["status"][office["id"]]
    (card,) = result["rooms"]
    assert card["temperature_sensor"] == "sensor.wall"
    assert not card["can_control"]  # The room's Auto switch is still restricted.
    assert card["today"] == [{"start": 0, "end": 1440, "target": 18, "label": "Éco"}]
    assert (
        not {"profiles", "plans", "rules", "contacts", "assignments", "idle"}
        & card.keys()
    )
    for item in rooms:
        with pytest.raises(Unauthorized):
            await request(hass, "mode", user=user, room_id=item["id"], manual=True)
        with pytest.raises(Unauthorized):
            await request(
                hass,
                "manual_temperature",
                user=user,
                room_id=item["id"],
                revision=1,
                temperature=20,
                auto_target=18,
            )
    assert not any(state["manual"] for state in manager.ctrl.status.values())
    events = []
    connection = SimpleNamespace(
        user=user,
        subscriptions={},
        send_result=lambda _: None,
        send_event=lambda _, event: events.append(event),
    )
    handler, _ = hass.data["websocket_api"]["climate_manager/subscribe"]
    handler(hass, connection, {"id": 1, "type": "climate_manager/subscribe"})
    assert events == [result]
    try:
        readable.clear()
        manager.notify()
        await hass.async_block_till_done()
        assert events[-1]["rooms"] == [] and events[-1]["status"] == {}
        user.permissions.check_entity = lambda entity, policy: True
        reply = await request(hass, "mode", user=user, room_id=other["id"], manual=True)
        manual = reply["status"][other["id"]]
        assert manual["manual"]
        assert manual["profile"] is None and manual["target"] is None
        assert manual["paused_profile"] == other["profiles"]["idle"]
        assert "tolerance" not in manual
        assert (
            reply["status"][other["id"]]["manual_until"]
            == manager.memory[other["id"]]["since"] + 1800
        )
        assert "config" not in reply and "analysis" not in reply
        assert reply["rooms"][1]["can_control"]
        assert "today" not in reply["rooms"][1]
    finally:
        connection.subscriptions[1]()


@pytest.mark.asyncio
async def test_household_analysis_permissions(climate_server):
    """Filter both learning streams on each event, including a named hidden room."""
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    office, hidden = setup_rooms(hass)[:2]
    office.update(contacts=["binary_sensor.window"], temperature_sensor="sensor.wall")
    await manager.replace(
        0,
        {
            **manager.config,
            "rooms": [office, hidden],
            "outdoor_temperature_sensor": "sensor.outside",
            "solar_irradiance_sensor": "sensor.sun",
        },
    )
    await hass.async_block_till_done()
    source = manager.snapshot()["analysis"][office["id"]]["sensor"]
    assert source
    readable = {
        office["climate"],
        "sensor.wall",
        "binary_sensor.window",
        source,
        "sensor.outside",
        "sensor.sun",
    }
    user = SimpleNamespace(
        is_admin=False,
        permissions=SimpleNamespace(
            check_entity=lambda entity, policy: entity in readable
        ),
    )
    result = await request(hass, "get", user=user)
    assert result["rooms"][0]["decision_sensor"] == source
    assert result["rooms"][0]["outdoor_temperature_sensor"] == "sensor.outside"
    assert result["rooms"][0]["solar_irradiance_sensor"] == "sensor.sun"
    assert result["rooms"][0]["contacts"] == office["contacts"]
    assert "config" not in result and "analysis" not in result
    params = dict(user=user, hours=2, origins=[dict(at=0, air=18, target=20)])
    assert await request(hass, "forecast", room_id=office["id"], **params) == [None]
    with pytest.raises(Unauthorized):
        await request(hass, "forecast", room_id=hidden["id"], **params)
    events = {}
    connection = SimpleNamespace(
        user=user,
        subscriptions={},
        send_result=lambda _: None,
        send_event=lambda key, event: events.update({key: event}),
    )
    kind = "climate_manager/learning"
    handler, _ = hass.data["websocket_api"][kind]
    try:
        for i, args in enumerate(
            [{"compact": True}, {"room_id": office["id"]}, {"room_id": hidden["id"]}], 1
        ):
            handler(hass, connection, {"id": i, "type": kind, **args})
        assert set(events[1]) == set(events[2]) == {office["id"]}
        assert "heating" in events[2][office["id"]]
        assert events[3] == {}
        readable.remove(source)
        assert (
            "decision_sensor" not in (await request(hass, "get", user=user))["rooms"][0]
        )
        readable.add(source)
        for entity in (
            "binary_sensor.window",
            "sensor.wall",
            "sensor.outside",
            "sensor.sun",
            office["climate"],
        ):
            readable.remove(entity)
            with pytest.raises(Unauthorized):
                await request(hass, "forecast", room_id=office["id"], **params)
            if entity in ("sensor.outside", "sensor.sun"):
                filtered = (await request(hass, "get", user=user))["rooms"][0]
                assert "outdoor_temperature_sensor" not in filtered
                assert "solar_irradiance_sensor" not in filtered
            manager.learning.changed()
            await hass.async_block_till_done()
            assert events == {1: {}, 2: {}, 3: {}}
            if entity == "binary_sensor.window":
                filtered = (await request(hass, "get", user=user))["rooms"][0]
                assert "decision_sensor" not in filtered
                assert "contacts" not in filtered
            readable.add(entity)
            manager.learning.changed()
            await hass.async_block_till_done()
            assert set(events[2]) == {office["id"]}
    finally:
        for stop in connection.subscriptions.values():
            stop()


@pytest.mark.parametrize("script", _SCRIPTS)
def test_panel_identity(tmp_path, script):
    """A changed dependency invalidates the entire module graph and element."""
    for filename in _SCRIPTS:
        (tmp_path / filename).write_text("original")
    name = _panel_name(tmp_path, "1.0.0-dev.3")
    assert name == _panel_name(tmp_path, "1.0.0-dev.3")
    assert name != _panel_name(tmp_path, "1.0.0-dev.4")
    (tmp_path / script).write_text("modified")
    assert name != _panel_name(tmp_path, "1.0.0-dev.3")


@pytest.mark.asyncio
async def test_manual_temperature_guards(climate_server):
    """A stale or invalid panel command must never re-enable or retarget a valve."""
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    office = dict(room(0), rules=[])
    climate = office["climate"]
    attrs = {
        "temperature": 18,
        "min_temp": 5,
        "max_temp": 25,
        "target_temp_step": 0.5,
        "hvac_modes": ["heat", "off"],
        "supported_features": 1,
    }
    hass.states.async_set(climate, "heat", attrs)
    await manager.replace(0, {**manager.config, "rooms": [office]})

    async def reject(reason, target=19, revision=1, **options):
        with pytest.raises(ValueError, match=reason):
            await request(
                hass,
                "manual_temperature",
                room_id=office["id"],
                revision=revision,
                temperature=target,
                **options,
            )

    await reject("Manuel")
    await reject("Configuration modifiée", revision=0, auto_target=18)
    await reject("automatique a changé", auto_target=17)
    await reject("inchangée", 18, auto_target=18)
    await reject("réservé", 5, auto_target=18)
    await reject("hors limites", 26, auto_target=18)
    await reject("Pas de consigne", 18.2, auto_target=18)
    assert not manager.ctrl.status[office["id"]]["manual"]
    await manager.ctrl.async_mode(office["id"], True)
    await reject("automatique a changé", auto_target=18)
    await reject("Configuration modifiée", revision=0)
    await reject("réservé", 5)
    await reject("hors limites", 26)
    await reject("Pas de consigne", 18.2)
    hass.states.async_set(climate, "off", attrs)
    await reject("chauffage")
    hass.states.async_set(climate, "heat", attrs)
    await manager.ctrl.async_enable(False)
    await reject("suspension du pilotage")
    await reject("suspension du pilotage", auto_target=18)
    assert manager.revision == 1


@pytest.mark.asyncio
async def test_entry_and_yaml(climate_server):
    hass, entry, url = climate_server
    panels = hass.data[frontend.DATA_PANELS]
    panel = panels["climate-manager"].config["_panel_custom"]
    version = (await async_get_integration(hass, "climate_manager")).manifest["version"]
    name = panel["name"]
    assert name.startswith("climate-manager-panel-")
    assert panel["module_url"] == f"/climate_manager/{version}/{name}/panel.js"
    async with aiohttp.ClientSession() as session:
        for script in _SCRIPTS:
            async with session.get(
                urljoin(url + panel["module_url"], script)
            ) as response:
                assert response.status == 200
                assert "javascript" in response.content_type
                assert "max-age=" in response.headers["Cache-Control"]
    hass.states.async_set(
        "climate.test",
        "heat",
        {
            "temperature": 18,
            "hvac_modes": ["heat", "off"],
            "min_temp": 5,
            "max_temp": 25,
            "target_temp_step": 0.5,
            "supported_features": 1,
        },
    )
    hass.states.async_set("input_select.mode_maison", "Présent")
    source = """version: 4
config:
  common_rules:
    - nom: Congés
      conditions: [{condition: state, entity_id: input_select.mode_maison, state: Absent}]
      targets: {test: vacances}
      return_entity: input_datetime.retour
    - nom: Absence
      conditions: [{condition: state, entity_id: input_select.mode_maison, state: Absent}]
      targets: {test: away, salon: 16.5}
  rooms:
    - id: test
      name: Test
      climate: climate.test
      temperature_sensor: sensor.test_temperature
      humidity_sensor: sensor.test_humidity
      strategy: heating
      assignments: {idle: idle}
      profiles:
        home: {name: Confort, temperature: 21, tolerance: 0}
        idle: {name: Éco, temperature: 18, tolerance: 0}
        night: {name: Nuit, temperature: 17, tolerance: 0}
        away: {name: Absent, temperature: 16, tolerance: 0}
        vacances: {name: Vacances, temperature: 15, tolerance: 0}
        Lecture: {name: Lecture, temperature: 20.5, tolerance: 0}
      advance: 3
      contacts: []
      delay: 2
      plans:
        - name: Standard
          conditions: []
          week: [[{start: 540, end: 1440, target: home}], [], [], [], [], [], []]
        - name: Congés
          conditions: [{condition: state, entity_id: binary_sensor.holiday, state: 'on'}]
          week: [[], [], [], [], [], [], [{start: 0, end: 1440, target: 18.5}]]
      rules:
        - nom: Lecture
          conditions:
            - condition: state
              entity_id: schedule.internal
              attribute: target
              state: idle
          profil: Lecture
    - id: salon
      name: Séjour
      climate: climate.salon
      strategy: heating
      assignments: {idle: idle}
      profiles:
        home: {name: Confort, temperature: 20.5, tolerance: 0}
        idle: {name: Éco, temperature: 19, tolerance: 0}
        night: {name: Nuit, temperature: 18, tolerance: 0}
        away: {name: Absent, temperature: 16, tolerance: 0}
      advance: 0
      contacts: [binary_sensor.fenetre]
      delay: 5
      plans:
        - name: Standard
          conditions: []
          week: [[], [], [], [], [], [], []]
      rules: []
"""
    data = await request(hass, "import", yaml=source)
    assert data["revision"] == 0
    assert (await request(hass, "get"))["version"] == 9
    with pytest.raises(ValueError, match="Version"):
        await request(hass, "import", yaml=source.replace("version: 4", "version: 3"))
    with pytest.raises(ValueError, match="Stratégie"):
        await request(
            hass,
            "import",
            yaml=source.replace("strategy: heating", "strategy: cooling"),
        )
    draft = data["config"]
    expected = yaml.safe_load(source)
    for item in expected["config"]["rooms"]:
        item.pop("assignments")
        item.pop("advance")
    former = expected["config"]["common_rules"][0]
    converted = draft["common_rules"][0]["conditions"][0]
    assert converted["condition"] == "template"
    assert former.pop("return_entity") in converted["value_template"]
    former["conditions"].insert(0, converted)
    assert draft == expected["config"]
    assert not (await request(hass, "get"))["config"]["rooms"]
    saved = await request(hass, "save", revision=0, config=draft)
    await hass.async_block_till_done()
    assert saved["revision"] == 1 and not saved["status"]["test"]["error"]
    sensor = "sensor.climate_manager_test_origine_de_la_consigne"
    assert hass.states.get(sensor).state == saved["status"]["test"]["source"], (
        hass.states.async_entity_ids()
    )
    assert not hass.states.get("sensor.climate_manager_test")
    await request(hass, "mode", room_id="test", manual=True)
    backup = (await request(hass, "export"))["yaml"]
    assert "Séjour" in backup
    assert yaml.safe_load(backup) == {"version": 7, "config": draft}
    restored = await request(hass, "import", yaml=backup)
    assert restored == {"revision": 1, "config": draft}
    with pytest.raises(ValueError, match="condition invalide"):
        await request(
            hass,
            "import",
            yaml=backup.replace("condition: state", "condition: trigger"),
        )
    with pytest.raises(ValueError, match="déjà"):
        await request(
            hass, "import", yaml=backup.replace("climate.salon", "climate.test")
        )
    assert (await request(hass, "get"))["revision"] == 1
    assert await hass.config_entries.async_reload(entry.entry_id)
    assert panels["climate-manager"].config["_panel_custom"] == panel
    await hass.async_block_till_done()
    assert (await request(hass, "get"))["status"]["test"]["manual"]
    assert hass.states.get(sensor).state == "manual"
    await request(hass, "save", revision=1, config={"common_rules": [], "rooms": []})
    await hass.async_block_till_done()
    assert not hass.states.get(sensor)
    with pytest.raises(ValueError, match="modifiée ailleurs"):
        await request(hass, "save", **restored)
    restored = await request(hass, "import", yaml=backup)
    assert (await request(hass, "save", **restored))["config"] == draft
    assert await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ValueError, match="not_loaded"):
        await request(hass, "get")


@pytest.mark.parametrize(
    "text",
    [
        "",
        "rooms: []",
        "version: 4\nconfig: {}",
        "version: true\nconfig: {}",
        "version: 4\nconfig: [",
        "version: 4\nconfig: !include settings.yaml",
        "version: 4\nconfig: &ref [*ref]",
        "version: 4\nconfig: {common_rules: [], rooms: [1], rooms: []}",
        "version: 4\nconfig: {common_rules: [], rooms: []}\n" + "#" * MAX_BYTES,
    ],
)
def test_invalid_yaml(text):
    with pytest.raises(ValueError):
        _parse(text)


@pytest.mark.asyncio
async def test_rule_yaml_is_admin_only_and_never_applies_a_draft(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    await manager.replace(0, {"rooms": rooms, "common_rules": []})
    draft = room(0)
    draft["profiles"]["new"] = {"name": "Cinéma", "temperature": 20, "tolerance": 0}
    rule = {
        "nom": "Cinéma",
        "conditions": [
            {"condition": "state", "entity_id": "switch.plug_0", "state": "on"}
        ],
        "profil": "new",
    }
    viewer = SimpleNamespace(is_admin=False)
    args = {"rooms": [draft], "room_id": draft["id"]}
    for kind, fields in [
        ("export_rule", {"rule": rule}),
        ("import_rule", {**args, "yaml": "nom: Règle"}),
    ]:
        with pytest.raises(Unauthorized):
            await request(hass, kind, user=viewer, **fields)
    text = (await request(hass, "export_rule", rule=rule))["yaml"]
    assert yaml.safe_load(text) == rule
    assert (await request(hass, "import_rule", yaml=text, **args)) == {"rule": rule}
    for invalid in (
        "nom: [",
        "nom: !include test.yaml",
        "nom: &alias Test",
        text + "nom: Doublon",
        text.replace("profil: new", "profil: missing"),
        text.replace("condition: state", "condition: trigger"),
        text + "min_duration: -1",
        text + "min_duration: 0.5",
        text + "activation: 2",
        text + "deactivation: 5",
        text + "temperature: .nan",
        "- nom: Liste",
    ):
        with pytest.raises(ValueError, match="invalid_config"):
            await request(hass, "import_rule", yaml=invalid, **args)
    with pytest.raises(ValueError, match="invalid_config"):
        await request(hass, "import_rule", yaml=text, rooms=rooms)
    with pytest.raises(ValueError, match="Pièce inconnue"):
        await request(hass, "import_rule", yaml=text, rooms=rooms, room_id="unknown")
    assert manager.config == {"rooms": rooms, "common_rules": []}
    assert manager.revision == 1


@pytest.mark.asyncio
async def test_stale_mode_after_reassignment_and_failed_manual_service(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    first, second = setup_rooms(hass)[:2]
    first.update(rules=[], manual_duration="indefinite")
    await manager.replace(0, {"rooms": [first], "common_rules": []})
    replacement = dict(first, climate=second["climate"])
    await manager.replace(1, {"rooms": [replacement], "common_rules": []})
    key = first["id"]
    guest = SimpleNamespace(
        is_admin=False, permissions=SimpleNamespace(check_entity=lambda *_: True)
    )
    for user in (None, guest):
        with pytest.raises(ValueError, match="Configuration modifiée"):
            await request(hass, "mode", room_id=key, manual=True, revision=1, user=user)
    assert not manager.ctrl.status[key]["manual"]

    async def fail(call):
        raise ValueError("thermostat")

    hass.services.async_register("climate", "set_temperature", fail)
    with pytest.raises(ValueError, match="invalid_config"):
        await request(
            hass,
            "manual_temperature",
            room_id=key,
            temperature=19,
            auto_target=17,
            revision=2,
        )
    assert not manager.ctrl.status[key]["manual"]
    with pytest.raises(ValueError, match="service_failed"):
        await request(
            hass,
            "manual_temperature",
            room_id=key,
            temperature=19,
            auto_target=18,
            revision=2,
        )
    await hass.async_block_till_done()
    state = manager.ctrl.status[key]
    assert state["manual"] and state["manual_until"] is None and state["actual"] == 18
    climate = second["climate"]
    hass.states.async_set(
        climate, "heat", dict(hass.states.get(climate).attributes, temperature=19)
    )
    await hass.async_block_till_done()
    state = manager.ctrl.status[key]
    assert state["manual"] and state["actual"] == 19
    setup_rooms(hass)
    reply = await request(
        hass, "mode", room_id=key, manual=False, revision=2, user=guest
    )
    assert not reply["status"][key]["manual"]
