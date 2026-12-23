"""Exercise an isolated HA Core entry, admin commands and a real HA schedule."""

import asyncio
from pathlib import Path
from types import SimpleNamespace

import aiohttp
import ifaddr
import pytest
from homeassistant import bootstrap, loader
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.helpers import aiohttp_client


class LocalResolver(aiohttp.ThreadedResolver):
    """No multicast or discovery on the test host."""

    real_close = aiohttp.ThreadedResolver.close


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
async def test_entry_and_calendar(tmp_path, monkeypatch, unused_tcp_port):
    monkeypatch.setattr(
        ifaddr,
        "get_adapters",
        lambda: [ifaddr.Adapter("lo", "lo", [ifaddr.IP("127.0.0.1", 8, "lo")], 1)],
    )
    monkeypatch.setattr(
        aiohttp_client, "_async_make_resolver", lambda _: LocalResolver()
    )
    (tmp_path / "custom_components").symlink_to(
        Path(__file__).parents[1] / "custom_components"
    )
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config.skip_pip = True
    config = {
        "homeassistant": {"time_zone": "Europe/Paris", "country": "FR"},
        "http": {"server_port": unused_tcp_port, "server_host": "127.0.0.1"},
        "frontend": {},
        "schedule": {
            "test": {
                "name": "Test",
                "monday": [
                    {"from": "09:00", "to": "24:00", "data": {"target": "home"}}
                ],
            }
        },
    }
    try:
        assert await bootstrap.async_from_config_dict(config, hass)
        await hass.async_start()
        flow = await hass.config_entries.flow.async_init(
            "climate_manager", context={"source": SOURCE_USER}
        )
        entry = (await hass.config_entries.flow.async_configure(flow["flow_id"], {}))[
            "result"
        ]
        await hass.async_block_till_done()
        async with aiohttp.ClientSession() as session:
            async with session.get(
                f"http://127.0.0.1:{unused_tcp_port}/climate_manager/panel.js"
            ) as response:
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
            room["simulation"]
            and room["advance"] == 3
            and room["profiles"]["home"] == 21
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
    finally:
        await hass.async_stop()
