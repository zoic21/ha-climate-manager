"""Climate Manager, local scheduling for existing thermostats."""

from functools import partial
from hashlib import sha256
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.const import Platform
from homeassistant.helpers import config_validation as cv
from homeassistant.loader import async_get_integration
from homeassistant.util.hass_dict import HassKey

from . import api
from .const import DOMAIN, PANEL
from .entity import setup_devices
from .learning import Learning, learning_store
from .manager import Manager, storage_path
from .references import REGISTRY, References

_FRONTEND = HassKey[tuple[str, str]](f"{DOMAIN}_frontend")
_SCRIPTS = ("panel.js", "analysis.js", "forecast.js", "drawer.js", "schedule.js")

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.SWITCH,
    Platform.SELECT,
    Platform.NUMBER,
    Platform.BUTTON,
]


def _panel_name(directory: Path, version: str) -> str:
    """Identify the whole UI, even when installing main without a version bump."""
    digest = sha256(version.encode())
    for script in _SCRIPTS:
        digest.update(script.encode())
        digest.update((directory / script).read_bytes())
    return f"climate-manager-panel-{digest.hexdigest()[:16]}"


async def async_setup(hass, config):
    """Routes live for the lifetime of the HA instance, including entry reloads."""
    directory = Path(__file__).parent / "www"
    version = (await async_get_integration(hass, DOMAIN)).manifest["version"]
    name = await hass.async_add_executor_job(_panel_name, directory, version)
    # A query string on panel.js would not propagate to its relative imports.
    base = f"/{DOMAIN}/{version}/{name}"
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(f"{base}/{script}", str(directory / script), True)
            for script in _SCRIPTS
        ]
    )
    hass.data[_FRONTEND] = (name, f"{base}/panel.js")
    api.register(hass)
    return True


async def async_setup_entry(hass, entry):
    manager = Manager(hass, entry.entry_id)
    await manager.load()
    manager.learning = Learning(manager)
    entry.runtime_data = manager
    setup_devices(hass, entry)
    name, module_url = hass.data[_FRONTEND]
    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL,
        webcomponent_name=name,
        sidebar_title="Climate Manager",
        sidebar_icon="mdi:home-thermometer",
        module_url=module_url,
        require_admin=False,
        # hass-tabs-subpage already applies the safe insets to its toolbar and tabs.
        handle_safe_area=True,
    )
    try:
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
        await manager.learning.start()
        await manager.start()
    except BaseException:
        if manager.active:
            await manager.stop()
        if manager.learning.config is not None:
            await manager.learning.stop()
        frontend.async_remove_panel(hass, PANEL)
        await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
        raise
    hass.data[DOMAIN] = manager
    providers = hass.data.setdefault(REGISTRY, {})
    providers[DOMAIN] = References(manager)
    manager.notify()
    return True


async def async_unload_entry(hass, entry):
    manager = entry.runtime_data
    async with manager.lock:
        if not await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
            return False
        hass.data.pop(DOMAIN, None)
        hass.data[REGISTRY].pop(DOMAIN, None)
        frontend.async_remove_panel(hass, PANEL)
        await manager.stop()
        await manager.learning.stop()
    return True


async def async_remove_entry(hass, entry):
    await learning_store(hass, entry.entry_id).async_remove()
    path = storage_path(hass, entry.entry_id)
    for suffix in ("", ".v4.bak", ".v5.bak", ".v6.bak", ".v7.bak", ".v8.bak"):
        file = path.with_name(path.name + suffix)
        await hass.async_add_executor_job(partial(file.unlink, missing_ok=True))
