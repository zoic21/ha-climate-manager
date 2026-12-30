"""Protocol tests with explicit timestamps. No real-time sleeps or hardware calls."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from homeassistant.core import Context, HomeAssistant
from homeassistant.util import dt as dt_util
from test_engine import mode_config

from custom_components.climate_manager.controller import Controller
from custom_components.climate_manager.engine import control
from custom_components.climate_manager.manager import valid_memory
from custom_components.climate_manager.strategy import Heating


def command(value):
    if value is None:
        return None
    if value == "off":
        return {"hvac_mode": "off"}
    return {"hvac_mode": "heat", "temperature": value}


def cycle(memory, actual, now, target=20.5, **overrides):
    status = {"command": command(target), "error": None, **overrides}
    return control(memory, command(actual), status, now)


def test_confirm_deadlines_are_absolute_even_after_late_echoes():
    memory = {}
    for now, actual, expected, wake in [
        (0, 18, 20.5, 30),
        (18, 20.5, None, 30),
        (30, 18, 20.5, 90),
        (30, 18, None, 90),
        (45, 20.5, None, 90),
        (90, 18, 20.5, 120),
        (115, 20.5, None, 120),
        (120, 20.5, None, None),
    ]:
        memory, sent, scheduled = cycle(memory, actual, now)
        assert (sent, scheduled) == (command(expected), wake)
    assert memory == {"order": command(20.5)}
    assert cycle(memory, 22, 126) == (
        {"manual": True, "auto_target": None, "since": 126},
        None,
        None,
    )


def test_missed_intervals_do_not_cause_bursts_or_loop_at_timeout():
    memory, _, _ = cycle({}, 18, 0)
    memory, sent, wake = cycle(memory, 18, 98)
    assert (sent, wake) == (command(20.5), 120)
    assert cycle(memory, 18, 100)[1:] == (None, 120)
    status = {"command": command(20.5), "error": None}
    assert control(memory, command(18), status, 120)[1:] == (None, 180)
    assert status["error"]
    memory, sent, wake = cycle(memory, 18, 1800)
    assert (sent, wake) == (command(20.5), 2700)
    assert cycle(memory, 18, 1801)[1:] == (None, 2700)


def test_unconfirmed_order_retries_until_echo_or_new_decision():
    memory, _, _ = cycle({}, 17, 0, target=22)
    for now, expected, wake in [
        (30, True, 90),
        (90, True, 120),
        (120, False, 180),
        (179, False, 180),
        (180, True, 300),
        (300, True, 600),
        (600, True, 1500),
        (1500, True, 2400),
        (2400, True, 3300),
    ]:
        status = {"command": command(22), "error": None}
        memory, sent, due = control(memory, command(17), status, now)
        assert (sent, due) == (command(22) if expected else None, wake)
        assert valid_memory(memory, Heating())
        assert bool(status["error"]) == (now >= 120)
        assert cycle(memory, 17, now, target=22)[1:] == (None, wake)
    assert cycle(memory, 22, 2401, target=22) == ({"order": command(22)}, None, None)
    assert cycle(memory, 19, 2401, target=22)[0]["manual"]
    assert cycle(memory, 17, 3300, target=None, source="gap") == ({}, None, None)
    new, sent, due = cycle(memory, 17, 2401, target=18)
    assert (sent, due) == (command(18), 2431)
    assert "retry" not in new
    assert not cycle(new, 22, 2410, target=18)[0].get("manual")
    assert cycle(new, 22, 2520, target=18)[0]["manual"]


def test_confirmation_code_is_independent_of_timeout_and_message(monkeypatch):
    monkeypatch.setattr(
        "custom_components.climate_manager.engine.CHECKS", (30, 90, 135)
    )
    memory, _, _ = cycle({}, 17, 0, target=22)
    status = {"command": command(22), "error": None}
    control(memory, command(17), status, 135)
    assert status["error"] == "Ordre non confirmé après 135 s"
    assert status["error_code"] == "command_unconfirmed"


def test_late_retry_does_not_send_again_at_the_next_boundary():
    memory, _, _ = cycle({}, 17, 0, target=22)
    memory, sent, due = cycle(memory, 17, 299, target=22)
    assert (sent, due) == (command(22), 419)
    assert cycle(memory, 17, 300, target=22)[1:] == (None, 419)
    assert cycle(memory, 17, 419, target=22, error="Ouverture")[1] is None
    assert cycle(memory, 17, 419, target=22)[1:] == (command(22), 600)
    for invalid in (False, None, "180", 119, float("inf")):
        assert not valid_memory({**memory, "retry": invalid}, Heating())


def test_new_target_gets_own_deadlines_and_tolerates_previous_reply():
    memory, _, _ = cycle({}, 18, 0)
    memory, sent, wake = cycle(memory, 18, 10, target="off")
    assert (sent, wake) == (command("off"), 40)
    assert cycle(memory, 20.5, 20, target="off")[1:] == (None, 40)
    assert cycle(memory, 22, 20, target="off")[0]["manual"]


def test_short_gap_remembers_only_the_cancelled_order_until_its_deadline():
    pending, _, _ = cycle({}, 18, 0, target=21)
    gap, sent, due = cycle(pending, 18, 10, target=None, source="gap")
    assert sent is None and due == 120
    assert valid_memory(gap, Heating())
    assert cycle(gap, 18, 90, target=None, source="gap") == (gap, None, 120)
    assert cycle(gap, 18, 120, target=None, source="gap") == ({}, None, None)
    for next_target in (18, 19):
        memory, _, _ = cycle(gap, 18, 95, target=next_target)
        assert valid_memory(memory, Heating())
        assert not cycle(memory, 21, 119, target=next_target)[0].get("manual")
        assert cycle(memory, 21, 120, target=next_target)[0]["manual"]
        assert cycle(memory, 23, 100, target=next_target)[0]["manual"]
    assert not valid_memory({"echo": command(21)}, Heating())
    assert not valid_memory({"until": 120}, Heating())
    assert not valid_memory({**gap, "until": True}, Heating())


@pytest_asyncio.fixture
async def clock(tmp_path, monkeypatch):
    hass = HomeAssistant(str(tmp_path))
    await hass.async_start()
    now = datetime.now(UTC).replace(microsecond=0) + timedelta(seconds=2)
    monkeypatch.setattr(
        "custom_components.climate_manager.controller.dt_util.now", lambda: now
    )
    room = {
        "id": "a",
        "name": "Bureau",
        "climate": "climate.a",
        "contacts": [],
        "delay": 0,
        "plans": [
            {
                "name": "Normal",
                "week": [
                    [{"start": 0, "end": 1440, "target": "idle"}] for _ in range(7)
                ],
                "conditions": [],
            }
        ],
        "rules": [],
        "strategy": "heating",
        "profiles": {
            "idle": {"name": "Éco", "temperature": 20, "tolerance": 0},
            "away": {"name": "Absent", "temperature": 16, "tolerance": 0},
            "night": {"name": "Nuit", "temperature": 17, "tolerance": 0},
            "home": {"name": "Confort", "temperature": 21, "tolerance": 0},
        },
    }
    config = mode_config(room)
    hass.states.async_set("input_select.mode", "Présent")
    attrs = {"temperature": 20, "hvac_modes": ["heat", "off"], "supported_features": 1}
    hass.states.async_set("climate.a", "heat", attrs)
    calls = []

    async def record(call):
        calls.append(call.data.get("temperature", call.data.get("hvac_mode")))

    async def save():
        pass

    async def advance(seconds):
        nonlocal now
        now += timedelta(seconds=seconds)
        await controller._refresh("a")
        await hass.async_block_till_done()

    hass.services.async_register("climate", "set_temperature", record)
    hass.services.async_register("climate", "set_hvac_mode", record)
    controller = Controller(hass, config, {}, save, lambda: None)
    await controller.async_start()
    try:
        yield controller, hass, attrs, calls, advance
    finally:
        await controller.async_stop()
        await hass.async_stop()


@pytest.mark.asyncio
async def test_retry_reopens_an_off_valve_until_it_reports_heat(clock):
    ctrl, hass, attrs, _, advance = clock
    requests = []

    async def record(call):
        requests.append(dict(call.data))

    hass.services.async_register("climate", "set_temperature", record)
    await ctrl.async_mode("a", True)
    hass.states.async_set("climate.a", "off", dict(attrs, temperature=18))
    await hass.async_block_till_done()
    await ctrl.async_mode("a", False)
    await advance(30)
    await advance(150)
    assert (
        requests == [dict(entity_id="climate.a", hvac_mode="heat", temperature=20)] * 3
    )
    hass.states.async_set("climate.a", "heat", dict(attrs, temperature=18))
    await hass.async_block_till_done()
    await advance(120)
    assert len(requests) == 4
    assert requests[-1] == {"entity_id": "climate.a", "temperature": 20}
    hass.states.async_set("climate.a", "heat", attrs)
    await hass.async_block_till_done()
    await advance(300)
    assert not ctrl.status["a"]["fault"] and len(requests) == 4


@pytest.mark.asyncio
async def test_new_target_resumes_immediately(clock):
    ctrl, hass, _, calls, advance = clock
    await ctrl.async_mode("a", True)
    hass.states.async_set(
        "input_select.mode", "Absent", timestamp=dt_util.now().timestamp()
    )
    await hass.async_block_till_done()
    assert not ctrl.status["a"]["manual"]
    assert calls == [16]
    await advance(30)
    assert calls == [16, 16]


@pytest.mark.asyncio
async def test_indefinite_manual_survives_mode_changes(clock):
    ctrl, hass, _, calls, advance = clock
    ctrl.planners["a"].room["manual_duration"] = "indefinite"
    await ctrl.async_mode("a", True)
    for mode in ("Absent", "Présent"):
        hass.states.async_set(
            "input_select.mode", mode, timestamp=dt_util.now().timestamp()
        )
        await hass.async_block_till_done()
        await advance(20)
    await advance(60)
    assert ctrl.status["a"]["manual"] and not calls


@pytest.mark.asyncio
@pytest.mark.parametrize(("manual", "provisional"), [(False, 22), (True, 5)])
@pytest.mark.parametrize("removed", [False, True])
async def test_valve_recovery_ignores_provisional_readings(
    clock, manual, provisional, removed
):
    ctrl, hass, attrs, calls, advance = clock
    if manual:
        await ctrl.async_mode("a", True)
    if removed:
        hass.states.async_remove("climate.a")
    else:
        hass.states.async_set("climate.a", "unavailable")
    await hass.async_block_till_done()
    hass.states.async_set(
        "climate.a",
        "heat",
        dict(attrs, temperature=provisional),
        timestamp=dt_util.now().timestamp(),
    )
    await hass.async_block_till_done()
    assert ctrl.status["a"]["manual"] is manual
    await advance(10)
    hass.states.async_set(
        "climate.a", "heat", attrs, timestamp=dt_util.now().timestamp()
    )
    await hass.async_block_till_done()
    await advance(20)
    assert ctrl.status["a"]["manual"] is manual
    assert not calls and not ctrl.status["a"]["fault"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outage", "away", "reading", "expected"),
    [
        (90, False, 18, [20]),
        (90000, False, 18, [20]),
        (90000, False, "off", [20]),
        (90000, True, 20, [16]),
        (90000, True, 16, []),
        (90000, True, 18, [16]),
    ],
)
async def test_auto_recovery_uses_the_current_target(
    clock, outage, away, reading, expected
):
    """A valve can restart at a different setting without a user action."""
    ctrl, hass, attrs, calls, advance = clock
    assert ctrl.memory["a"]["order"] == command(20)
    hass.states.async_set("climate.a", "unavailable")
    await hass.async_block_till_done()
    if away:
        hass.states.async_set("input_select.mode", "Absent")
    await advance(outage)
    hass.states.async_set(
        "climate.a",
        "off" if reading == "off" else "heat",
        attrs if reading == "off" else dict(attrs, temperature=reading),
        timestamp=dt_util.now().timestamp(),
    )
    await hass.async_block_till_done()
    await advance(29)
    assert not calls and not ctrl.status["a"]["manual"]
    await advance(1)
    assert not ctrl.status["a"]["manual"] and not ctrl.status["a"]["fault"]
    assert calls == expected
    assert ctrl.memory["a"]["order"] == command(16 if away else 20)
    assert valid_memory(ctrl.memory["a"], Heating())

    # A subsequent physical adjustment must still suspend automatic control.
    hass.states.async_set("climate.a", "heat", dict(attrs, temperature=22))
    await hass.async_block_till_done()
    assert ctrl.status["a"]["manual"] and calls == expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("duration", "kept"), [("indefinite", True), ("next", False), (60, False)]
)
async def test_manual_policy_survives_long_outage(clock, duration, kept):
    ctrl, hass, attrs, calls, advance = clock
    ctrl.planners["a"].room["manual_duration"] = duration
    await ctrl.async_mode("a", True)
    hass.states.async_set("climate.a", "unavailable")
    await hass.async_block_till_done()
    hass.states.async_set("input_select.mode", "Absent")
    await advance(25 * 3600)
    hass.states.async_set(
        "climate.a",
        "heat",
        dict(attrs, temperature=18),
        timestamp=dt_util.now().timestamp(),
    )
    await hass.async_block_till_done()
    assert not calls
    await advance(30)
    assert ctrl.status["a"]["manual"] is kept
    assert calls == ([] if kept else [16])


@pytest.mark.asyncio
async def test_recovery_with_coalesced_outage_and_missing_setpoint(clock):
    ctrl, hass, attrs, calls, advance = clock
    # Both events reach the subscription before the next controller cycle.
    hass.states.async_set("climate.a", "unknown")
    hass.states.async_set(
        "climate.a",
        "heat",
        dict(attrs, temperature=None),
        timestamp=dt_util.now().timestamp(),
    )
    await hass.async_block_till_done()
    await advance(30)
    assert not calls and ctrl.status["a"]["fault"]
    hass.states.async_set("climate.a", "heat", dict(attrs, temperature=18))
    await hass.async_block_till_done()
    assert calls == [20] and not ctrl.status["a"]["manual"]


@pytest.mark.asyncio
async def test_recovery_replaces_pending_order_but_recognizes_late_reply(clock):
    ctrl, hass, attrs, calls, advance = clock
    await ctrl.async_force("a", "night")
    assert calls == [17]
    hass.states.async_set("climate.a", "unavailable")
    await hass.async_block_till_done()
    await ctrl.async_force("a", "away")
    hass.states.async_set(
        "climate.a",
        "heat",
        dict(attrs, temperature=18),
        timestamp=dt_util.now().timestamp(),
    )
    await hass.async_block_till_done()
    await advance(30)
    assert calls == [17, 16] and not ctrl.status["a"]["manual"]
    assert valid_memory(ctrl.memory["a"], Heating())
    hass.states.async_set("climate.a", "heat", dict(attrs, temperature=17))
    await hass.async_block_till_done()
    assert not ctrl.status["a"]["manual"] and calls == [17, 16]


@pytest.mark.asyncio
async def test_recovery_does_not_wait_for_an_expired_order(clock):
    ctrl, hass, attrs, calls, advance = clock
    await ctrl.async_force("a", "night")
    hass.states.async_set("climate.a", "unavailable")
    await hass.async_block_till_done()
    await advance(180)
    hass.states.async_set(
        "climate.a", "heat", attrs, timestamp=dt_util.now().timestamp()
    )
    await hass.async_block_till_done()
    await advance(30)
    assert calls == [17, 17] and not ctrl.status["a"]["fault"]


@pytest.mark.asyncio
async def test_confirmed_five_resumes_only_after_valve_recovery(clock):
    ctrl, hass, attrs, calls, advance = clock
    await ctrl.async_mode("a", True)
    hass.states.async_set("climate.a", "unavailable")
    hass.states.async_set(
        "climate.a",
        "heat",
        dict(attrs, temperature=5),
        timestamp=dt_util.now().timestamp(),
    )
    await hass.async_block_till_done()
    await advance(29)
    assert ctrl.status["a"]["manual"] and not calls
    await advance(1)
    assert not ctrl.status["a"]["manual"] and calls == [20]


@pytest.mark.asyncio
async def test_second_outage_and_explicit_adjustment_during_recovery(clock):
    ctrl, hass, attrs, calls, advance = clock
    for _ in range(2):
        hass.states.async_set("climate.a", "unavailable")
        await hass.async_block_till_done()
        assert ctrl.status["a"]["fault"] and ctrl.status["a"]["wait_until"] is None
        hass.states.async_set(
            "climate.a", "heat", attrs, timestamp=dt_util.now().timestamp()
        )
        await hass.async_block_till_done()
        await advance(5)
    hass.states.async_set(
        "climate.a",
        "heat",
        dict(attrs, temperature=22),
        context=Context(user_id="user"),
    )
    await hass.async_block_till_done()
    assert ctrl.status["a"]["manual"]
    await advance(30)
    assert ctrl.status["a"]["manual"] and not calls


@pytest.mark.asyncio
async def test_auto_resume_survives_an_update_during_journal_write(clock):
    ctrl, hass, attrs, calls, _ = clock
    await ctrl.async_mode("a", True)
    hass.states.async_set("climate.a", "heat", dict(attrs, temperature=22))
    await hass.async_block_till_done()

    async def changed_during_write():
        ctrl.save = original
        hass.states.async_set(
            "climate.a", "heat", dict(attrs, temperature=22, min_temp=5)
        )
        await asyncio.sleep(0)

    original = ctrl.save
    ctrl.save = changed_during_write
    await ctrl.async_mode("a", False)
    await hass.async_block_till_done()
    assert not ctrl.status["a"]["manual"]
    assert calls == [20]


@pytest.mark.asyncio
async def test_resume_while_unavailable_and_manual_during_retry(clock):
    ctrl, hass, attrs, calls, advance = clock
    hass.states.async_set("climate.a", "unavailable")
    await ctrl.async_mode("a", True)
    await ctrl.async_mode("a", False)
    hass.states.async_set(
        "climate.a",
        "heat",
        attrs | {"temperature": 22},
        timestamp=dt_util.now().timestamp(),
    )
    await hass.async_block_till_done()
    assert not calls
    assert ctrl.status["a"]["wait_until"] == dt_util.now().timestamp() + 30
    assert not ctrl.status["a"]["fault"]
    await advance(30)
    assert calls == [20]
    assert ctrl.status["a"]["wait_until"] is None
    await ctrl.async_mode("a", True)
    await advance(90)
    assert calls == [20]
    hass.states.async_set("climate.a", "heat", attrs | {"temperature": 5})
    await hass.async_block_till_done()
    assert calls == [20, 20]


def test_pending_timer_is_not_lost_while_contact_waits():
    memory, _, _ = cycle({}, 18, 0)
    assert cycle(memory, 18, 10, error="Ouverture")[1:] == (None, 30)
    assert cycle(memory, None, 45, error="Indisponible")[1:] == (None, 90)
    assert cycle(memory, None, 90)[1:] == (None, 120)
    assert cycle(memory, None, 120)[1:] == (None, None)


@pytest.mark.asyncio
async def test_startup_at_five_and_ambient_reading_do_not_reset_timer(clock):
    ctrl, hass, attrs, calls, _ = clock
    await ctrl.async_stop()
    hass.states.async_set("climate.a", "heat", attrs | {"temperature": 5})
    replacement = Controller(
        hass, ctrl.config, {"a": {"manual": True}}, ctrl.save, ctrl.notify
    )
    try:
        await replacement.async_start()
        await hass.async_block_till_done()
        timer = replacement._timers["a"]
        hass.states.async_set(
            "climate.a", "heat", attrs | {"temperature": 5, "current_temperature": 21.5}
        )
        await hass.async_block_till_done()
        assert replacement._timers["a"] == timer
        assert calls == [20]
    finally:
        await replacement.async_stop()


@pytest.mark.asyncio
async def test_manual_expiry_with_open_window(clock):
    ctrl, hass, _, calls, advance = clock
    ctrl.planners["a"].room["manual_duration"] = 1
    await ctrl.async_mode("a", True)
    ctrl.planners["a"].room["contacts"] = ["binary_sensor.window"]
    hass.states.async_set("binary_sensor.window", "on")
    hass.states.async_set(
        "input_select.mode", "Absent", timestamp=dt_util.now().timestamp()
    )
    await hass.async_block_till_done()
    assert ctrl._timers["a"][0] <= dt_util.now().timestamp() + 60
    await advance(60)
    assert not ctrl.status["a"]["manual"]
    assert ctrl.status["a"]["target"] == "off"
    assert calls == ["off"]


@pytest.mark.asyncio
async def test_storage_hold_requires_explicit_retry(clock):
    ctrl, hass, attrs, calls, advance = clock
    save = ctrl.save

    async def broken_store():
        raise OSError("no space")

    ctrl.save = broken_store
    hass.states.async_set("climate.a", "heat", attrs | {"temperature": 5})
    await hass.async_block_till_done()
    ctrl.save = save
    await advance(1800)
    assert not calls and ctrl.status["a"]["error"]
    assert ctrl.status["a"]["error_code"] == "journal_unavailable"
    await ctrl.async_mode("a", False)
    await hass.async_block_till_done()
    assert calls == [20]
    assert not ctrl.status["a"]["error"]


@pytest.mark.parametrize(("initial", "late"), [(18, 22), (19, "off"), ("off", 20)])
def test_return_to_reported_value_preserves_only_the_cancelled_order(initial, late):
    pending, _, _ = cycle({}, initial, 1, target=late)
    memory, send, due = cycle(pending, initial, 11, target=initial)
    assert send is None and due == 121
    assert cycle(memory, initial, 16, target=initial) == (memory, None, 121)
    # A different user adjustment, or even the same value after expiry, wins.
    assert cycle(memory, 23, 16, target=initial)[0]["manual"]
    assert cycle(memory, late, 121, target=initial)[0]["manual"]
    assert cycle(memory, initial, 121, target=initial) == (
        {"order": command(initial)},
        None,
        None,
    )
    correction, send, due = cycle(memory, late, 16, target=initial)
    assert send == command(initial) and due == 46
    assert cycle(correction, late, 17, target=initial)[1:] == (None, 46)


@pytest.mark.asyncio
async def test_timed_manual_restarts_on_valve_change_not_room_temperature(clock):
    ctrl, hass, attrs, calls, advance = clock
    ctrl.planners["a"].room["manual_duration"] = 10
    start = dt_util.now().timestamp()
    hass.states.async_set("climate.a", "heat", dict(attrs, temperature=23))
    await hass.async_block_till_done()
    assert ctrl.status["a"]["manual_until"] == start + 600
    await advance(120)
    hass.states.async_set("input_select.mode", "Absent")
    hass.states.async_set(
        "climate.a", "heat", dict(attrs, temperature=23, current_temperature=19)
    )
    await hass.async_block_till_done()
    assert ctrl.status["a"]["manual_until"] == start + 600
    hass.states.async_set("climate.a", "heat", dict(attrs, temperature=22))
    await hass.async_block_till_done()
    assert ctrl.status["a"]["manual_until"] == start + 720
    await advance(599)
    assert ctrl._timers["a"][0] == start + 720
    assert ctrl.status["a"]["manual"] and not calls
    await advance(1)
    assert not ctrl.status["a"]["manual"] and calls == [16]
    assert ctrl.status["a"]["manual_until"] is None


@pytest.mark.asyncio
async def test_manual_timer_survives_outage_and_explicit_auto_cancels_it(clock):
    ctrl, hass, attrs, calls, advance = clock
    ctrl.planners["a"].room["manual_duration"] = 5
    await ctrl.async_mode("a", True)
    until = ctrl.status["a"]["manual_until"]
    await advance(100)
    hass.states.async_set("climate.a", "unavailable")
    await hass.async_block_till_done()
    hass.states.async_set(
        "climate.a",
        "heat",
        dict(attrs, temperature=23),
        timestamp=dt_util.now().timestamp(),
    )
    await hass.async_block_till_done()
    await advance(30)
    assert ctrl.status["a"]["manual_until"] == until and not calls
    await ctrl.async_mode("a", False)
    await hass.async_block_till_done()
    assert calls == [20]
    assert ctrl.status["a"]["manual_until"] is None
    assert not ctrl.status["a"]["manual"]


@pytest.mark.asyncio
async def test_user_service_restarts_timer_and_global_pause_never_sends(clock):
    ctrl, hass, _, calls, advance = clock
    ctrl.planners["a"].room["manual_duration"] = 5
    await ctrl.async_mode("a", True)
    await advance(100)
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": "climate.a", "temperature": 22},
        context=Context(user_id="user"),
        blocking=True,
    )
    await hass.async_block_till_done()
    assert ctrl.status["a"]["manual_until"] == dt_util.now().timestamp() + 300
    await ctrl.async_enable(False)
    hass.states.async_set("input_select.mode", "Absent")
    await advance(360)
    assert calls == [22]
    await ctrl.async_enable(True)
    await hass.async_block_till_done()
    assert not ctrl.status["a"]["manual"] and calls == [22, 16]


@pytest.mark.asyncio
async def test_manual_confirmation_does_not_restart_the_timer(clock):
    ctrl, hass, attrs, _, advance = clock
    ctrl.planners["a"].room["manual_duration"] = 2
    user = Context(user_id="user")
    await hass.services.async_call(
        "climate",
        "set_temperature",
        {"entity_id": "climate.a", "temperature": 22},
        context=user,
        blocking=True,
    )
    await hass.async_block_till_done()
    until = dt_util.now().timestamp() + 120
    assert ctrl.status["a"]["manual_until"] == until
    await advance(20)
    hass.states.async_set(
        "climate.a", "heat", dict(attrs, temperature=22), context=user
    )
    await hass.async_block_till_done()
    assert ctrl.status["a"]["manual_until"] == until
    await advance(30)
    hass.states.async_set("climate.a", "heat", dict(attrs, temperature=21))
    await hass.async_block_till_done()
    assert ctrl.status["a"]["manual_until"] == until + 50


@pytest.mark.asyncio
async def test_resume_compares_automatic_targets_not_the_valve(clock):
    ctrl, hass, attrs, calls, _ = clock
    hass.states.async_set("climate.a", "heat", dict(attrs, temperature=17))
    await hass.async_block_till_done()
    await ctrl.async_recalculate()
    assert ctrl.status["a"]["manual"] and not calls
    assert ctrl.memory["a"]["auto_target"] == 20
    hass.states.async_set("input_select.mode", "Nuit")
    await hass.async_block_till_done()
    assert not ctrl.status["a"]["manual"]
    assert ctrl.status["a"]["target"] == 17 and not calls


@pytest.mark.asyncio
async def test_stop_during_journal_write_does_not_count_an_unsent_order(clock):
    ctrl, hass, _, calls, _ = clock
    before = ctrl.memory["a"]
    persisted = []

    async def save():
        persisted.append(ctrl.memory["a"])
        if len(persisted) == 1:
            hass.async_create_task(ctrl.async_stop())
            await asyncio.sleep(0)

    ctrl.save = save
    hass.states.async_set("input_select.mode", "Nuit")
    await hass.async_block_till_done()
    assert not calls
    assert "sent" in persisted[0]
    assert ctrl.memory["a"] == persisted[-1] == before


@pytest.mark.parametrize("first", [19, "off"])
def test_distinct_late_echoes_expire_independently(first):
    memory = {}
    for now, target in enumerate((first, 20, 21)):
        memory, sent, wake = cycle(memory, 18, now * 10, target)
        assert (sent, wake) == (command(target), now * 10 + 30)
        assert valid_memory(memory, Heating())
    assert cycle(memory, first, 25, 21)[1:] == (None, 50)
    assert cycle(memory, first, 50, 21)[1:] == (command(21), 110)
    assert cycle(memory, first, 120, 21)[0]["manual"]
    assert not cycle(memory, 20, 120, 21)[0].get("manual")
    assert cycle(memory, 20, 130, 21)[0]["manual"]
    gap, sent, wake = cycle(memory, 18, 25, None, source="gap")
    assert not sent and wake == 120
    assert cycle(gap, 18, 120, None, source="gap")[2] == 130
    assert cycle(gap, 18, 140, None, source="gap") == ({}, None, None)
    again = cycle(memory, 18, 30, first)[0]
    assert valid_memory(again, Heating()) and len(again["echoes"]) == 2
    assert cycle(again, 18, 31, None, source="gap")[2] == 130


@pytest.mark.asyncio
async def test_user_beats_echo_and_shutdown_compensates_during_write(clock):
    ctrl, hass, attrs, calls, _ = clock
    await ctrl.async_force("a", "night")
    await ctrl.async_force("a", "home")
    await hass.async_block_till_done()
    hass.states.async_set(
        "climate.a",
        "heat",
        dict(attrs, temperature=17),
        context=Context(user_id="user"),
    )
    await hass.async_block_till_done()
    assert ctrl.status["a"]["manual"]
    previous = ctrl.memory["a"]
    started, release = asyncio.Event(), asyncio.Event()
    journal = []

    async def write():
        journal.append(ctrl.memory["a"])
        started.set()
        await release.wait()

    ctrl.save = write
    task = asyncio.create_task(ctrl.async_mode("a", False))
    await asyncio.wait_for(started.wait(), 3)
    task.cancel()
    stopped = asyncio.create_task(ctrl.async_stop())
    await asyncio.sleep(0)
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    await stopped
    await hass.async_block_till_done()
    assert len(journal) == 2 and journal[-1] == ctrl.memory["a"] == previous
    assert calls == [17, 21]


@pytest.mark.parametrize("value", [7, 16.3, 26])
def test_legacy_readings_survive_conversion_to_multiple_echoes(value):
    memory = {
        "echo": command(value),
        "until": 90,
        "order": command(9),
        "before": command(18),
        "sent": 1,
        "step": 0,
        "previous": command(17),
        "intermediate": command(15),
    }
    assert valid_memory(memory, Heating())
    result, sent, _ = cycle(memory, 18, 2, 20)
    assert valid_memory(result, Heating()) and sent == command(20)
    assert cycle(result, value, 3, 20)[1] is None
    single = cycle(result, 18, 90, 20)[0]
    assert valid_memory(single, Heating()) and single["echo"] == command(9)
