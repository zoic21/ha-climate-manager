"""Climate Manager, local scheduling for existing thermostats."""

from functools import partial
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.helpers import config_validation as cv

from . import api
from .const import DOMAIN, PANEL
from .entity import setup_devices
from .manager import Manager, storage_path

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.SWITCH,
    Platform.SELECT,
    Platform.NUMBER,
    Platform.BUTTON,
]


async def async_setup(hass, config):
    """Routes live for the lifetime of the HA instance, including entry reloads."""
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                f"/{DOMAIN}/{script}",
                str(Path(__file__).parent / "www" / script),
                False,
            )
            for script in ("panel.js", "analysis.js", "drawer.js")
        ]
    )
    api.register(hass)
    return True


async def async_setup_entry(hass, entry):
    manager = Manager(hass, entry.entry_id)
    await manager.load()
    entry.runtime_data = manager
    setup_devices(hass, entry)
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL,
        webcomponent_name="climate-manager-panel",
        sidebar_title="Climate Manager",
        sidebar_icon="mdi:home-thermometer",
        module_url=f"/{DOMAIN}/panel.js",
        require_admin=True,
    )
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        await manager.start()
    except BaseException:
        frontend.async_remove_panel(hass, PANEL)
        await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        raise
    hass.data[DOMAIN] = manager
    manager.notify()
    return True


async def async_unload_entry(hass, entry):
    manager = entry.runtime_data
    async with manager.lock:
        if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
            return False
        hass.data.pop(DOMAIN, None)
        frontend.async_remove_panel(hass, PANEL)
        await manager.stop()
    return True


async def async_remove_entry(hass, entry):
    await hass.async_add_executor_job(
        partial(storage_path(hass, entry.entry_id).unlink, missing_ok=True)
    )
