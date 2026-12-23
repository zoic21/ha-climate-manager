"""Start a private HA instance with the Climate Manager panel on loopback."""

import json
from pathlib import Path

import aiohttp
import ifaddr
import pytest_asyncio
from homeassistant import bootstrap, config_entries, loader
from homeassistant.components.http.config import async_get_and_load_store
from homeassistant.components.onboarding import STEPS, STORAGE_VERSION
from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.helpers import aiohttp_client


class LocalResolver(aiohttp.ThreadedResolver):
    """No multicast or discovery on the test host."""

    real_close = aiohttp.ThreadedResolver.close


@pytest_asyncio.fixture
async def climate_server(tmp_path, monkeypatch, unused_tcp_port):
    storage = tmp_path / ".storage"
    storage.mkdir()
    (storage / "onboarding").write_text(
        json.dumps(
            {
                "key": "onboarding",
                "version": STORAGE_VERSION,
                "minor_version": 1,
                "data": {"done": STEPS},
            }
        )
    )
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
        "homeassistant": {
            "time_zone": "Europe/Paris",
            "country": "FR",
            "language": "fr",
        },
        "http": {"server_port": unused_tcp_port, "server_host": "127.0.0.1"},
        "frontend": {},
        "recorder": {},
        "history": {},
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
        # Confirm the temporary loopback port before opening the panel.
        http_store = await async_get_and_load_store(hass)
        if http_store.pending is not None:
            await http_store.async_promote_pending()
        flow = await hass.config_entries.flow.async_init(
            "climate_manager", context={"source": SOURCE_USER}
        )
        entry = (await hass.config_entries.flow.async_configure(flow["flow_id"], {}))[
            "result"
        ]
        await hass.async_block_till_done()
        yield hass, entry, f"http://127.0.0.1:{unused_tcp_port}"
    finally:
        await hass.async_stop()


@pytest_asyncio.fixture
async def conditions_hass(tmp_path):
    hass = HomeAssistant(str(tmp_path))
    loader.async_setup(hass)
    hass.config_entries = config_entries.ConfigEntries(hass, {})
    hass.config.skip_pip = True
    try:
        assert await bootstrap.async_load_base_functionality(hass)
        await hass.async_start()
        yield hass
    finally:
        await hass.async_stop()
