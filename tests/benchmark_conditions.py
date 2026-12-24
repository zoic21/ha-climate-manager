"""Opt-in benchmark. Use this file and conftest.py on both checkouts."""

import asyncio
from datetime import timedelta
from statistics import median
from time import perf_counter_ns

import aiohttp
import pytest
from homeassistant.core import callback
from homeassistant.util import dt as dt_util

from custom_components.climate_manager.controller import Controller


def room(index):
    return {
        "id": f"room_{index}",
        "name": f"Bureau {index}",
        "climate": f"climate.room_{index}",
        "contacts": [],
        "delay": 2,
        "strategy": "heating",
        "assignments": {
            "idle": "idle",
            "night": "night",
            "away": "away",
            "vacation": None,
        },
        "profiles": {
            "home": {"name": "Confort", "temperature": 21, "tolerance": 0},
            "idle": {"name": "Éco", "temperature": 18, "tolerance": 0},
            "night": {"name": "Nuit", "temperature": 17, "tolerance": 0},
            "away": {"name": "Absent", "temperature": 16, "tolerance": 0},
        },
        "advance": 0,
        "plans": [
            {
                "name": "Standard",
                "conditions": [],
                "week": [
                    [{"start": 0, "end": 1440, "target": "idle"}] for _ in range(7)
                ],
            }
        ],
        "rules": [
            {
                "nom": "Prise",
                "profil": "home",
                "conditions": [
                    {
                        "condition": "state",
                        "entity_id": f"switch.plug_{index}",
                        "state": "on",
                    },
                ],
            },
            {
                "nom": "Séchage",
                "temperature": 19,
                "minimum": True,
                "conditions": [
                    {
                        "condition": "numeric_state",
                        "entity_id": f"sensor.humidity_{index}",
                        "above": "input_number.limit",
                    },
                    {
                        "condition": "state",
                        "entity_id": "schedule.internal",
                        "attribute": "target",
                        "state": "idle",
                    },
                ],
            },
        ],
    }


def setup_rooms(hass):
    @callback
    def accept_order(call):
        # Exercise the normal dispatch path without injecting extra sensor events.
        assert call.data["temperature"] in (18, 19, 21)

    hass.services.async_register("climate", "set_temperature", accept_order)
    rooms = [room(i) for i in range(7)]
    for i, item in enumerate(rooms):
        hass.states.async_set(
            item["climate"],
            "heat",
            {"temperature": 18, "hvac_modes": ["heat", "off"], "supported_features": 1},
        )
        hass.states.async_set(f"switch.plug_{i}", "off")
        hass.states.async_set(f"sensor.humidity_{i}", "58")
    hass.states.async_set("input_number.limit", "57")
    return rooms


@pytest.mark.asyncio
async def test_benchmark(conditions_hass):
    hass = conditions_hass
    rooms = setup_rooms(hass)

    async def save():
        pass

    ctrl = Controller(
        hass,
        {"mode_entity": "", "return_entity": "", "rooms": rooms},
        {},
        save,
        lambda: None,
    )
    await ctrl.async_start()
    await hass.async_block_till_done()

    get = hass.states.get
    planner = ctrl.planners["room_0"]
    now = dt_util.now()
    for scenario in ("same", "local", "shared"):
        times = []
        for _ in range(9):
            count = 5000 if scenario == "same" else 400
            start = perf_counter_ns()
            for i in range(count):
                if scenario == "same":
                    planner.evaluate(now, get)
                    continue
                if scenario == "local":
                    hass.states.async_set("sensor.humidity_0", "58" if i % 2 else "56")
                else:
                    hass.states.async_set("input_number.limit", "57" if i % 2 else "59")
                await asyncio.sleep(0)
                await asyncio.sleep(0)
                assert ctrl.status["room_0"]["target"] == (19 if i % 2 else 18)
                assert ctrl.status["room_6"]["target"] == (
                    18 if scenario == "shared" and not i % 2 else 19
                )
            times.append((perf_counter_ns() - start) / count / 1000)
        print(
            f"{scenario}: {median(times):.2f} µs (median, {len(times)} runs of {count})"
        )
    await ctrl.async_stop()


@pytest.mark.asyncio
@pytest.mark.parametrize("with_history", [False, True])
async def test_notifications(climate_server, with_history):
    """Measure loop responsiveness with Recorder, decision sensors and a panel."""
    hass, entry, url = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)
    await manager.replace(0, {**manager.config, "rooms": rooms})
    await hass.async_block_till_done()
    user = await hass.auth.async_create_user("Test", group_ids=["system-admin"])
    refresh = await hass.auth.async_create_refresh_token(user, client_id=url + "/")
    token = hass.auth.async_create_access_token(refresh)
    async with (
        aiohttp.ClientSession() as session,
        session.ws_connect(url + "/api/websocket") as ws,
    ):
        assert (await ws.receive_json())["type"] == "auth_required"
        await ws.send_json({"type": "auth", "access_token": token})
        assert (await ws.receive_json())["type"] == "auth_ok"
        await ws.send_json({"id": 1, "type": "climate_manager/subscribe"})
        assert (await ws.receive_json())["success"]
        assert (await ws.receive_json())["type"] == "event"
        if with_history:
            await ws.send_json(
                {
                    "type": "history/stream",
                    "id": 2,
                    "start_time": (dt_util.utcnow() - timedelta(days=1)).isoformat(),
                    "entity_ids": [
                        manager.snapshot()["analysis"]["room_0"]["sensor"],
                        "climate.room_0",
                        "sensor.humidity_0",
                        "input_number.limit",
                    ],
                    "significant_changes_only": False,
                }
            )
            assert (await ws.receive_json())["success"]
        ping = 2
        for scenario in ("local", "shared"):
            peaks, counts = [], []
            for i in range(110):
                await asyncio.sleep(0.003)
                gaps = []
                last = perf_counter_ns()
                if scenario == "local":
                    hass.states.async_set("sensor.humidity_0", "58" if i % 2 else "56")
                else:
                    hass.states.async_set("input_number.limit", "57" if i % 2 else "59")
                # Sample the longest gap between runs of an independent task.
                for _ in range(8):
                    await asyncio.sleep(0)
                    now = perf_counter_ns()
                    gaps.append((now - last) / 1e6)
                    last = now

                # Finish the asynchronous command journal writes before the ping.
                # A pong can otherwise overtake the corresponding notification.
                await hass.async_block_till_done()
                ping += 1
                await ws.send_json({"id": ping, "type": "ping"})
                count = 0
                async with asyncio.timeout(5):
                    while (msg := await ws.receive_json())["type"] == "event":
                        if msg["id"] == 2:
                            continue
                        count += 1
                        status = msg["event"]["status"]
                assert msg == {"id": ping, "type": "pong"}
                assert count and status.keys() == manager.ctrl.status.keys()
                for key, decision in status.items():
                    changed = scenario == "shared" or key == "room_0"
                    assert decision["target"] == (18 if changed and not i % 2 else 19)
                if i >= 10:
                    peaks.append(max(gaps))
                    counts.append(count)
            print(
                f"{scenario} {with_history=}: {median(counts):g} events, "
                f"loop gap {median(peaks):.4f} ms median, {sorted(peaks)[94]:.4f} ms p95"
            )
