"""Admin-only WebSocket API shared by the panel and future dashboard cards."""

import logging

import probatio
from homeassistant.components import websocket_api as ws
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.dispatcher import async_dispatcher_connect

from .config_yaml import MAX_BYTES, export_yaml, preview
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)


def register(hass):
    for action, fields in {
        "get": {},
        "save": {probatio.Required("revision"): int, probatio.Required("config"): dict},
        "mode": {probatio.Required("room_id"): str, probatio.Required("manual"): bool},
        "manual_temperature": {
            probatio.Required("room_id"): str,
            probatio.Required("revision"): int,
            probatio.Required("temperature"): probatio.Any(int, float),
            probatio.Optional("auto_target"): probatio.Any(int, float),
        },
        "export": {},
        "import": {
            probatio.Required("yaml"): probatio.All(str, probatio.Length(max=MAX_BYTES))
        },
    }.items():
        handler = ws.require_admin(ws.async_response(handle))
        ws.async_register_command(
            hass,
            ws.websocket_command(
                {probatio.Required("type"): f"{DOMAIN}/{action}", **fields}
            )(handler),
        )
    ws.async_register_command(hass, subscribe)


@ws.websocket_command({probatio.Required("type"): f"{DOMAIN}/subscribe"})
@ws.require_admin
@callback
def subscribe(hass, connection, msg):
    """Push status only. Clients can spot a stale draft by its revision."""

    @callback
    def update():
        if manager := hass.data.get(DOMAIN):
            connection.send_event(msg["id"], manager.live_state())

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, DOMAIN, update)
    connection.send_result(msg["id"])
    update()


async def handle(hass, connection, msg):
    manager = hass.data.get(DOMAIN)
    if not manager:
        connection.send_error(msg["id"], "not_loaded", "Intégration indisponible")
        return
    action = msg["type"].split("/")[1]
    try:
        async with manager.lock:
            if not manager.active:
                raise ValueError(
                    "Intégration arrêtée. Rechargez-la avant de poursuivre."
                )
            if action == "export":
                config = manager.config
            elif action == "import":
                revision = manager.revision
            elif action == "manual_temperature":
                if msg["revision"] != manager.revision:
                    raise ValueError("Configuration modifiée. Actualisez le panneau.")
                command = manager.ctrl.manual_command(
                    msg["room_id"], msg["temperature"], msg.get("auto_target")
                )
            else:
                if action == "save":
                    await manager.replace(msg["revision"], msg["config"])
                elif action == "mode":
                    await manager.ctrl.async_mode(msg["room_id"], msg["manual"])
                result = manager.snapshot()
        if action == "manual_temperature":
            # The controller handles this user service call like any other
            # manual override. Only the device state confirms the new target.
            await hass.services.async_call(
                "climate",
                "set_temperature",
                command,
                blocking=True,
                context=connection.context(msg),
            )
            result = None
        elif action == "export":
            result = {"yaml": await hass.async_add_executor_job(export_yaml, config)}
        elif action == "import":
            result = {
                "revision": revision,
                "config": await preview(hass, msg["yaml"]),
            }
        connection.send_result(msg["id"], result)
    except (ValueError, KeyError, TypeError) as err:
        connection.send_error(msg["id"], "invalid_config", str(err))
    except HomeAssistantError, OSError:
        _LOGGER.exception("Climate Manager operation failed")
        connection.send_error(
            msg["id"],
            "operation_failed",
            "Échec de l’opération. Consultez le journal Home Assistant.",
        )
