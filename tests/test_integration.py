"""Exercise an isolated HA Core entry, admin commands and a real HA schedule."""

import asyncio
from types import SimpleNamespace

import aiohttp
import pytest


async def request(hass, action, **kwargs):
    msg = {"id": 1, "type": "climate_manager/" + action, **kwargs}
    result = asyncio.get_running_loop().create_future()
    conn = SimpleNamespace(
        user=SimpleNamespace(is_admin=True),
        send_result=lambda _, value: result.set_result(value),
        send_error=lambda _, code, error: result.set_exception(
            ValueError(f"{code}: {error}")
        ),
    )
    handler, schema = hass.data["websocket_api"][msg["type"]]
    handler(hass, conn, schema(msg) if schema else msg)
    return await asyncio.wait_for(result, 10)


@pytest.mark.asyncio
async def test_entry_and_calendar(climate_server):
    hass, entry, url = climate_server
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{url}/climate_manager/panel.js") as response:
            assert response.status == 200
            assert "climate-manager-panel" in await response.text()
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
    hass.states.async_set(
        "input_text.profiles", '{"home":21,"vacances":16,"avance_h":3}'
    )
    data = await request(
        hass,
        "import",
        yaml="""use_blueprint:
  path: loic/thermostat.yaml
  input:
    thermostat: climate.test
    profiles_entity: input_text.profiles
    schedule: schedule.test
    mode_maison: input_select.mode_maison
    regles_piece:
      - nom: Congés
        conditions:
          - condition: state
            entity_id: schedule.test
            attribute: target
            state: idle
        profil: Confort
""",
    )
    assert not data["warnings"]
    draft = data["config"]
    room = draft["rooms"][0]
    assert (
        room["simulation"] and room["advance"] == 3 and room["profiles"]["home"] == 21
    )
    assert room["plans"][0]["week"][0] == [
        {"start": 540, "end": 1440, "target": "home"}
    ]
    assert room["rules"][0]["conditions"][0]["entity_id"] == "schedule.internal"
    assert not (await request(hass, "get"))["config"]["rooms"]
    room["simulation"] = False
    with pytest.raises(ValueError, match="simulation"):
        await request(hass, "save", revision=0, config=draft)
    room["simulation"] = True
    saved = await request(hass, "save", revision=0, config=draft)
    await hass.async_block_till_done()
    assert saved["revision"] == 1 and not saved["status"]["test"]["error"]
    sensor = "sensor.climate_manager_test"
    assert hass.states.get(sensor).attributes["simulation"]
    await request(hass, "mode", room_id="test", manual=True)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert (await request(hass, "get"))["status"]["test"]["manual"]
    assert hass.states.get(sensor).state == "manual"
    await request(hass, "save", revision=1, config={**draft, "rooms": []})
    await hass.async_block_till_done()
    assert not hass.states.get(sensor)
    assert hass.states.get("schedule.test")
    assert await hass.config_entries.async_unload(entry.entry_id)
    with pytest.raises(ValueError, match="not_loaded"):
        await request(hass, "get")
