"""Household controls, read-only analysis and administrator configuration."""

import asyncio
import logging

import probatio
from homeassistant.auth.permissions.const import POLICY_CONTROL, POLICY_READ
from homeassistant.components import websocket_api as ws
from homeassistant.core import callback
from homeassistant.exceptions import HomeAssistantError, Unauthorized
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.util import dt as dt_util

from .conditions import number
from .config_yaml import MAX_BYTES, export_rule, export_yaml, preview, preview_rule
from .const import DOMAIN, OUTDOOR, SOLAR, device_key
from .formats import API_VERSION
from .learning import SIGNAL, learning_entities
from .measurements import SINGLE_SENSORS, probes
from .physics import replay_forecasts
from .solar import MAX_WATTS
from .strategy import profile_style

_LOGGER = logging.getLogger(__name__)

_CARD_FIELDS = (
    "enabled",
    "manual",
    "manual_until",
    "target",
    "actual",
    "source",
    "rule",
    "profile",
    "profile_name",
    "plan",
    "next",
    "next_profile",
    "next_profile_name",
    "next_target",
    "fault",
    "error",
    "error_code",
    "wait_until",
    "window",
    "contact",
)


def _can_control(manager, user, room):
    """Changing Auto can issue an order to the thermostat as well."""
    allowed = user.permissions.check_entity
    if not allowed(room["climate"], POLICY_CONTROL):
        return False
    switch = er.async_get(manager.hass).async_get_entity_id(
        "switch", DOMAIN, f"{device_key(manager.entry_id, room['id'])}:auto"
    )
    return not switch or allowed(switch, POLICY_CONTROL)


def _can_read_model(manager, user, room):
    if user.is_admin:
        return True
    entities = (
        *learning_entities(room),
        manager.config.get(OUTDOOR),
        manager.config.get(SOLAR),
    )
    return all(
        user.permissions.check_entity(entity, POLICY_READ)
        for entity in entities
        if entity
    )


def _today(room, plan_name, day):
    """Resolve just the visible timeline, without sending the weekly schedules."""
    for plan in room["plans"]:
        if plan["name"] == plan_name:
            for slot in plan["week"][day]:
                profile = room["profiles"].get(slot["target"])
                if profile:
                    yield {
                        **slot,
                        "target": profile["temperature"],
                        "label": profile["name"],
                        **profile_style(profile),
                    }
                else:
                    yield slot
            return


def _panel_state(manager, user, *, live=False):
    """Apply the same access checks to initial reads, mode replies and push events."""
    if user.is_admin:
        return manager.live_state() if live else manager.snapshot()

    allowed = user.permissions.check_entity
    registry = er.async_get(manager.hass)
    day = dt_util.now().weekday()
    rooms = []
    status = {}
    for room in manager.config["rooms"]:
        if not allowed(room["climate"], POLICY_READ):
            continue
        key = room["id"]
        card = {field: room[field] for field in ("id", "name", "climate", "strategy")}
        card["can_control"] = _can_control(manager, user, room)
        can_read_model = _can_read_model(manager, user, room)
        if can_read_model:
            for field in (OUTDOOR, SOLAR):
                if manager.config.get(field):
                    card[field] = manager.config[field]
        for field in SINGLE_SENSORS:
            if (sensor := room.get(field)) and allowed(sensor, POLICY_READ):
                card[field] = sensor
        if (inputs := probes(room)) and all(
            allowed(entity, POLICY_READ) for entity in inputs
        ):
            sensor = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{device_key(manager.entry_id, key)}:ambient"
            )
            if sensor and allowed(sensor, POLICY_READ):
                card["ambient_sensor"] = sensor
        # The decision history can include the name of the opening sensor.
        contacts_visible = all(
            allowed(entity, POLICY_READ) for entity in room["contacts"]
        )
        if contacts_visible:
            # A partial list could incorrectly report that all openings are closed.
            if room["contacts"]:
                card["contacts"] = room["contacts"]
            sensor = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{device_key(manager.entry_id, key)}:source"
            )
            if sensor and allowed(sensor, POLICY_READ):
                card["decision_sensor"] = sensor
        rooms.append(card)
        if state := manager.ctrl.status.get(key):
            visible = status[key] = {field: state[field] for field in _CARD_FIELDS}
            if "tolerance" in state:
                visible.update(
                    base_target=state["base_target"], tolerance=state["tolerance"]
                )
                if can_read_model and state.get("correction_reason"):
                    visible["correction_reason"] = state["correction_reason"]
            for field in ("profile_style", "next_profile_style", "paused_profile"):
                if field in state:
                    visible[field] = state[field]
            if not contacts_visible:
                visible["window"] = visible["contact"] = None
                if state["error_code"] == "contact_unavailable":
                    visible["error"] = "Contact indisponible"
            if state["enabled"] and not state["manual"]:
                card["today"] = list(_today(room, state["plan"], day))
    return {
        "version": API_VERSION,
        "revision": manager.revision,
        "startup_until": manager.ctrl.startup_until,
        "rooms": rooms,
        "status": status,
    }


def register(hass):
    learning_fields = {
        probatio.Required("room_id"): str,
        probatio.Required("revision"): int,
    }
    yaml_input = probatio.All(str, probatio.Length(max=MAX_BYTES))
    temperature = probatio.All(
        probatio.Any(int, float), probatio.Range(min=-90, max=150)
    )
    minutes = probatio.All(probatio.Any(int, float), probatio.Range(min=0, max=1500))
    origin = {
        probatio.Required("at"): probatio.All(
            int, probatio.Range(min=0, max=253402300800000)
        ),
        probatio.Required("air"): temperature,
        probatio.Required("target"): temperature,
        probatio.Optional("outdoor"): temperature,
        probatio.Optional("irradiance"): probatio.All(
            probatio.Any(int, float), number, probatio.Range(min=0, max=MAX_WATTS)
        ),
        probatio.Optional("elapsed"): minutes,
        probatio.Optional("stopped"): minutes,
        probatio.Optional("heating_minutes"): probatio.All(
            probatio.Any(int, float), probatio.Range(min=0, max=20160)
        ),
    }
    for action, fields in {
        "get": {},
        "forecast": {
            probatio.Required("room_id"): str,
            probatio.Required("hours"): probatio.All(int, probatio.In((1, 2, 4))),
            probatio.Required("origins"): probatio.All(
                probatio.Length(min=1, max=128), [origin]
            ),
        },
        "reset_learning": learning_fields,
        "recalculate_learning": learning_fields,
        "recalculate_all_learning": {probatio.Required("revision"): int},
        "save": {probatio.Required("revision"): int, probatio.Required("config"): dict},
        "mode": {
            probatio.Required("room_id"): str,
            probatio.Required("manual"): bool,
            probatio.Optional("revision"): int,
        },
        "manual_temperature": {
            probatio.Required("room_id"): str,
            probatio.Required("revision"): int,
            probatio.Required("temperature"): probatio.Any(int, float),
            probatio.Optional("auto_target"): probatio.Any(int, float),
        },
        "export": {},
        "import": {probatio.Required("yaml"): yaml_input},
        "export_rule": {probatio.Required("rule"): dict},
        "import_rule": {
            probatio.Required("yaml"): yaml_input,
            probatio.Required("rooms"): [dict],
            probatio.Optional("room_id"): str,
        },
    }.items():
        handler = ws.async_response(handle)
        if action not in ("get", "forecast", "mode", "manual_temperature"):
            handler = ws.require_admin(handler)
        ws.async_register_command(
            hass,
            ws.websocket_command(
                {probatio.Required("type"): f"{DOMAIN}/{action}", **fields}
            )(handler),
        )
    ws.async_register_command(hass, subscribe)
    ws.async_register_command(hass, subscribe_learning)


@ws.websocket_command(
    {
        probatio.Required("type"): f"{DOMAIN}/learning",
        probatio.Optional("room_id"): str,
        probatio.Optional("compact"): bool,
    }
)
@callback
def subscribe_learning(hass, connection, msg):
    """Recheck the inputs of each model before sending its derived measurements."""

    @callback
    def update():
        if not (manager := hass.data.get(DOMAIN)):
            return
        user = connection.user
        visible = None
        if not user.is_admin:
            visible = {
                room["id"]
                for room in manager.config["rooms"]
                if _can_read_model(manager, user, room)
            }
        connection.send_event(
            msg["id"],
            manager.learning.summary(
                msg.get("room_id"), compact=msg.get("compact", False), visible=visible
            ),
        )

    connection.subscriptions[msg["id"]] = async_dispatcher_connect(hass, SIGNAL, update)
    connection.send_result(msg["id"])
    update()


@ws.websocket_command({probatio.Required("type"): f"{DOMAIN}/subscribe"})
@callback
def subscribe(hass, connection, msg):
    """Recheck visibility on each update, including after a configuration change."""

    @callback
    def update(_changed=None):
        if manager := hass.data.get(DOMAIN):
            connection.send_event(
                msg["id"], _panel_state(manager, connection.user, live=True)
            )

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
            user = connection.user
            if not user.is_admin and action in ("mode", "manual_temperature"):
                planner = manager.ctrl.planners.get(msg["room_id"])
                if (
                    not planner
                    or not user.permissions.check_entity(
                        planner.room["climate"], POLICY_READ
                    )
                    or not _can_control(manager, user, planner.room)
                ):
                    raise Unauthorized
            if action == "forecast":
                key = msg["room_id"]
                room = manager.learning.rooms.get(key)
                if not room or not _can_read_model(manager, user, room):
                    raise Unauthorized
                model = manager.learning.models[key]
                # Take a snapshot before releasing the lock to live observations.
                history = {
                    name: [row.copy() for row in model.history[name]]
                    for name in ("heating", "cooling", "peaks", "solar")
                    if name in model.history
                }
            elif action in (
                "reset_learning",
                "recalculate_learning",
                "recalculate_all_learning",
            ):
                if msg["revision"] != manager.revision:
                    raise ValueError("Configuration modifiée. Actualisez le panneau.")
                if action == "reset_learning":
                    await manager.learning.reset(msg["room_id"])
                    result = None
                else:
                    replay = manager.learning.recalculate(msg.get("room_id"))
            elif action == "export":
                config = manager.config
            elif action == "import":
                revision = manager.revision
            elif action == "manual_temperature":
                if msg["revision"] != manager.revision:
                    raise ValueError("Configuration modifiée. Actualisez le panneau.")
                command = manager.ctrl.manual_command(
                    msg["room_id"], msg["temperature"], msg.get("auto_target")
                )
            elif action in ("get", "save", "mode"):
                if action == "save":
                    await manager.replace(msg["revision"], msg["config"])
                elif action == "mode":
                    if "revision" in msg and msg["revision"] != manager.revision:
                        raise ValueError(
                            "Configuration modifiée. Actualisez le panneau."
                        )
                    await manager.ctrl.async_mode(msg["room_id"], msg["manual"])
                result = _panel_state(manager, user)
        if action == "forecast":
            result = await hass.async_add_executor_job(
                replay_forecasts, history, msg["origins"], msg["hours"], model.location
            )
            room = manager.learning.rooms.get(key)
            if (
                not room
                or manager.learning.models[key] is not model
                or not _can_read_model(manager, user, room)
            ):
                raise Unauthorized
        elif action in ("recalculate_learning", "recalculate_all_learning"):
            # Keep controls available during the query, even if the panel closes.
            try:
                results = await asyncio.shield(replay)
            except asyncio.CancelledError:
                if not replay.cancelled():
                    raise
                results = {}
            result = (
                results
                if action == "recalculate_all_learning"
                else results.get(msg["room_id"])
            )
            if not result:
                raise ValueError("Recalcul interrompu ou historique indisponible.")
        elif action == "manual_temperature":
            # The controller handles this user service call like any other
            # manual override. Only the device state confirms the new target.
            try:
                await hass.services.async_call(
                    "climate",
                    "set_temperature",
                    command,
                    blocking=True,
                    context=connection.context(msg),
                )
            except Unauthorized:
                raise
            except HomeAssistantError, OSError, ValueError, TypeError, KeyError:
                _LOGGER.exception("Manual temperature service failed")
                connection.send_error(
                    msg["id"],
                    "service_failed",
                    "Échec de l’appel au thermostat. Vérifiez le mode et la consigne relevée.",
                )
                return
            result = None
        elif action == "export_rule":
            result = {
                "yaml": await hass.async_add_executor_job(export_rule, msg["rule"])
            }
        elif action == "import_rule":
            result = {
                "rule": await preview_rule(
                    hass, msg["yaml"], msg["rooms"], msg.get("room_id")
                )
            }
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
    except Unauthorized:
        raise
    except HomeAssistantError, OSError:
        _LOGGER.exception("Climate Manager operation failed")
        connection.send_error(
            msg["id"],
            "operation_failed",
            "Échec de l’opération. Consultez le journal Home Assistant.",
        )
