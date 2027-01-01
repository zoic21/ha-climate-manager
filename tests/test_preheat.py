"""Comfort timing, user overrides, and feedback from a real HA controller."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from benchmark_conditions import room, setup_rooms
from homeassistant.util import dt as dt_util
from test_engine import mode_config
from test_learning import rise

from custom_components.climate_manager.config_yaml import _parse, export_yaml
from custom_components.climate_manager.engine import Planner
from custom_components.climate_manager.preheat import Comfort
from custom_components.climate_manager.thermal import DAY, HORIZON, Reading, RoomModel
from custom_components.climate_manager.validation import validate

TODAY = datetime.now(ZoneInfo("Europe/Paris"))
DUE = (TODAY + timedelta(days=14 - TODAY.weekday())).replace(
    hour=7, minute=0, second=0, microsecond=0
)


def settings():
    r = room(0)
    r.update(preheat=True, rules=[], contacts=["binary_sensor.window"])
    r["plans"][0]["week"] = [[{"start": 420, "end": 480, "target": "home"}]] + [
        [] for _ in range(6)
    ]
    return mode_config(r)


def test_preheat_yaml_and_optional_settings():
    config = settings()
    r = config["rooms"][0]
    for maximum in (0.5, 2, 4):
        r["preheat_max"] = maximum
        assert _parse(export_yaml(config)) == config
    for invalid in (True, 0, 0.25, 4.5, None, "1"):
        r["preheat_max"] = invalid
        with pytest.raises(ValueError):
            validate(config)
    del r["preheat_max"]
    r["preheat"] = 1
    with pytest.raises(ValueError):
        validate(config)
    del r["preheat"]
    assert _parse(export_yaml(config)) == config


def test_reliable_room_model_can_extrapolate_beyond_observed_half_degrees():
    m = RoomModel()
    point = Reading(10 * DAY, 18, 20, False)
    for day in range(1, 5):
        rise(m, day, 45)
    assert m.predict(point) is None
    rise(m, 5, 60)
    assert m.predict(point) == 45
    assert m.predict(Reading(10 * DAY, 20, 20, False)) == 0
    assert m.predict(Reading(10 * DAY, 17.9, 20, False)) == 47.25
    assert m.predict(Reading(10 * DAY, 19, 20, False, outdoor=-5)) == 22.5
    assert len(m.history["heating"]) == 5 and m.heating is None


@pytest.mark.asyncio
async def test_planner_bounds_and_protections(conditions_hass):
    hass = conditions_hass
    config = settings()
    r = config["rooms"][0]
    r.update(delay=0, preheat_max=0.5)
    r["plans"][0]["week"][0].insert(0, {"start": 0, "end": 420, "target": "night"})
    r["rules"] = [
        {
            "nom": "Blocage",
            "temperature": 17,
            "conditions": [
                {"condition": "state", "entity_id": "input_boolean.stop", "state": "on"}
            ],
        },
        {
            "nom": "Plancher",
            "temperature": 22,
            "minimum": True,
            "conditions": [
                {
                    "condition": "state",
                    "entity_id": "input_boolean.minimum",
                    "state": "on",
                }
            ],
        },
    ]
    set_state = hass.states.async_set
    for entity in (
        "binary_sensor.window",
        "input_boolean.stop",
        "input_boolean.minimum",
    ):
        set_state(entity, "off")
    set_state("input_select.mode", "Présent")
    p = Planner(config, r)
    await p.prepare(hass)
    log = Comfort()
    duration = 45

    def predict(room, stamp, due, target, limit):
        return log.plan(stamp, due, target, limit, lambda: duration)

    def at(minutes, forced=None):
        now = DUE - timedelta(minutes=minutes)
        return p.evaluate(now, hass.states.get, forced, predict)

    try:
        before, slot, deadline = at(31)
        assert before["target"] == 17 and slot == "night"
        assert deadline == (DUE - timedelta(minutes=30)).timestamp()
        s, slot, _ = at(30)
        assert (s["target"], s["source"], slot) == (21, "preheat", "night")
        assert p.explain()["planned"] == 17
        assert at(30, "idle")[0]["target"] == 18
        set_state("input_select.mode", "Nuit")
        assert at(20)[0]["source"] == "night"
        set_state("input_select.mode", "Absent")
        assert at(20)[0]["source"] == "away"
        set_state("input_select.mode", "Présent")
        set_state("binary_sensor.window", "on")
        assert at(20)[0]["target"] == "off"
        set_state("binary_sensor.window", "off")
        set_state("input_boolean.stop", "on")
        assert at(20)[0]["source"] == "rule"
        set_state("input_boolean.stop", "off")
        set_state("input_boolean.minimum", "on")
        assert at(20)[0]["target"] == 22
        set_state("input_boolean.minimum", "off")
        duration = 0
        assert at(20)[0]["target"] == 17
        duration = None
        assert at(20)[0]["target"] == 17
        duration = 12
        assert at(14)[2] == DUE.timestamp() - 12 * 60
        assert at(0)[0]["source"] == "schedule"
        assert at(-50)[0]["target"] == 21
        r["preheat"] = False
        assert at(3)[0]["target"] == 17
    finally:
        p.conditions.close()


def test_previous_schedule_attempts_survive_without_resuming_a_removed_lead():
    base = dict(sent=DAY, due=DAY + 3600, target=21, minutes=60)
    old = [
        dict(base, vacation=False, result="reached", arrival=DAY + 3600),
        dict(base, vacation=True, due=DAY + 7200),
    ]
    log = Comfort(old)
    assert log.summary()["total"] == 1
    assert "vacation" not in log.data()[0]
    assert (
        log.plan(DAY + 60, DAY + 7200, 21, 7200, lambda: None)["state"] == "unavailable"
    )
    assert Comfort(log.data()).summary() == log.summary()


def test_accuracy_excludes_interruptions_and_includes_misses():
    log = Comfort()
    for i, outcome in enumerate(("early", "late", "interrupted", "missed"), 1):
        due = i * DAY
        sent = due - 1800
        plan = log.plan(sent, due, 21, 7200, lambda: 30)
        log.sent(plan, sent)
        status = {"target": 21, "enabled": True, "source": "preheat", "preheat": plan}

        def measure(t, air, status=status):
            return log.observe(t, status, Reading(t, air, 21, False))

        assert not measure(sent, 19)
        assert not measure(sent + 300, 21)
        assert not measure(sent + 360, 20)
        if outcome == "interrupted":
            assert log.observe(sent + 420, dict(status, manual=True), None)
        elif outcome == "missed":
            for t in range(sent + 1200, sent + HORIZON, 1200):
                assert not measure(t, 20)
            assert measure(sent + HORIZON, 20)
        else:
            arrival = due + (-240 if outcome == "early" else 900)
            assert not measure(arrival, 21)
            assert measure(arrival + 300, 21)
            assert log.rows[-1].arrival == arrival
    stats = Comfort([{}, *log.data()]).summary()
    assert stats["total"] == 3 and stats["on_time"] == 33 and stats["error"] == 9.5
    assert [r["result"] for r in stats["recent"]] == [
        "missed",
        "interrupted",
        "reached",
        "reached",
    ]


@pytest.mark.asyncio
async def test_live_preheat_confirmation_manual_and_restart(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    r = setup_rooms(hass)[0]
    key, climate = r["id"], r["climate"]
    r.update(preheat=True, rules=[], temperature_sensor="sensor.wall")
    r["profiles"]["home"]["temperature"] = 20
    now = dt_util.now().replace(second=0, microsecond=0)
    due = now + timedelta(minutes=30)
    minute = due.hour * 60 + due.minute
    week = [[] for _ in range(7)]
    week[now.weekday()] = [dict(start=0, end=1440, target="idle")]
    week[due.weekday()] = (
        [dict(start=0, end=minute, target="idle")] if minute else []
    ) + [{"start": minute, "end": min(minute + 45, 1440), "target": "home"}]
    r["plans"][0]["week"] = week
    attrs = {**hass.states.get(climate).attributes, "current_temperature": 18.5}
    hass.states.async_set(climate, "heat", attrs)
    hass.states.async_set("sensor.wall", "18")
    await manager.replace(0, {**manager.config, "rooms": [r]})
    await hass.async_block_till_done()
    orders = []

    async def record(call):
        orders.append(call.data["temperature"])

    hass.services.async_register("climate", "set_temperature", record)
    model = manager.learning.models[key]
    model.interrupt()
    for i in range(5):
        rise(model, int(now.timestamp() // DAY) - 6 + i, 40)
    hass.states.async_set("sensor.wall", "unavailable")
    await manager.ctrl.async_recalculate()
    assert not orders
    hass.states.async_set("sensor.wall", "18")
    await manager.ctrl.async_recalculate()
    await hass.async_block_till_done()
    assert orders == [20]
    assert manager.ctrl.status[key]["source"] == "preheat"
    assert manager.ctrl.status[key]["pending"]
    hass.states.async_set(climate, "heat", dict(attrs, temperature=20))
    await hass.async_block_till_done()
    assert not manager.ctrl.status[key]["pending"]
    hass.states.async_set("sensor.wall", "19.9")
    await manager.ctrl.async_recalculate()
    await hass.async_block_till_done()
    assert orders == [20]
    assert manager.learning.comfort[key].rows[-1].result == "running"
    assert await hass.config_entries.async_reload(entry.entry_id)
    manager = entry.runtime_data
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["source"] == "preheat" and orders == [20]
    await manager.ctrl.async_mode(key, True)
    await hass.async_block_till_done()
    assert (
        manager.learning.summary()[key]["preheat"]["recent"][0]["result"]
        == "interrupted"
    )
    await manager.ctrl.async_recalculate()
    assert orders == [20]


@pytest.mark.asyncio
async def test_midnight_variant_and_rule_on_upcoming_slot(conditions_hass):
    hass = conditions_hass
    config = settings()
    config["common_rules"] = []
    r = config["rooms"][0]
    r["plans"].append(
        {
            "name": "Congés",
            "conditions": [
                {
                    "condition": "state",
                    "entity_id": "input_boolean.holiday",
                    "state": "on",
                }
            ],
            "week": [
                [
                    dict(start=0, end=10, target="idle"),
                    dict(start=10, end=120, target="home"),
                ],
                [],
                [],
                [],
                [],
                [],
                [dict(start=0, end=1440, target="idle")],
            ],
        }
    )
    r["rules"] = [
        {
            "nom": "Limiter le confort",
            "temperature": 19,
            "conditions": [
                {
                    "condition": "state",
                    "entity_id": "schedule.internal",
                    "attribute": "target",
                    "state": "home",
                },
                {
                    "condition": "state",
                    "entity_id": "input_boolean.limit",
                    "state": "on",
                },
            ],
        }
    ]
    hass.states.async_set("binary_sensor.window", "off")
    hass.states.async_set("input_boolean.holiday", "on")
    hass.states.async_set("input_boolean.limit", "off")
    p = Planner(config, r)
    await p.prepare(hass)
    log = Comfort()

    def predict(room, stamp, due, target, limit):
        return log.plan(stamp, due, target, limit, lambda: 40)

    def before():
        now = DUE.replace(hour=0) - timedelta(minutes=20)
        return p.evaluate(now, hass.states.get, predict=predict)[0]

    try:
        assert before()["source"] == "preheat"
        assert before()["preheat"]["due"] == DUE.replace(hour=0, minute=10).timestamp()
        hass.states.async_set("input_boolean.limit", "on")
        assert before()["target"] == 18
        assert p.explain()["rules"] == [0]
        hass.states.async_set("input_boolean.holiday", "off")
        assert before()["plan"] == "Standard"
        assert before()["source"] == "gap"
    finally:
        p.conditions.close()


def test_long_preheat_survives_reload_but_not_a_real_measurement_gap():
    sent = DAY
    due = sent + 2 * 3600
    log = Comfort()
    plan = log.plan(sent, due, 21, 7200, lambda: 120)
    log.sent(plan, sent)
    status = {"target": 21, "enabled": True, "source": "preheat", "preheat": plan}

    def sample(history, minute, air=19):
        t = sent + 60 * minute
        history.observe(t, status, Reading(t, air, 21, True))

    for minute in [5, 25, 45, 60]:
        sample(log, minute)
    saved = log.data()
    restored = Comfort(saved)
    sample(restored, 65)
    assert restored.rows[-1].result == "running"
    assert (
        restored.plan(sent + 65 * 60, due, 21, 7200, lambda: None)["state"] == "active"
    )
    sample(restored, 100)
    sample(restored, 116, 21)
    sample(restored, 121, 21)
    assert restored.summary()["error"] == 4
    gap = Comfort(saved)
    sample(gap, 106)
    assert gap.rows[-1].result == "interrupted" and not gap.summary()["total"]


@pytest.mark.asyncio
async def test_no_preheat_for_a_skipped_spring_slot(conditions_hass):
    config = settings()
    config["common_rules"] = []
    r = config["rooms"][0]
    r["plans"][0]["week"][6] = [
        dict(start=0, end=130, target="idle"),
        dict(start=130, end=160, target="home"),
    ]
    conditions_hass.states.async_set("binary_sensor.window", "off")
    planner = Planner(config, r)
    await planner.prepare(conditions_hass)
    try:
        # In Paris the whole 02:10–02:40 slot is skipped on this Sunday.
        now = datetime(2027, 3, 28, 1, 50, tzinfo=DUE.tzinfo)

        def predict(room, stamp, due, target, limit):
            return Comfort().plan(stamp, due, target, limit, lambda: 45)

        status, _, _ = planner.evaluate(
            now, conditions_hass.states.get, predict=predict
        )
        assert status["target"] == 18 and "preheat" not in status
    finally:
        planner.conditions.close()


def test_prestop_requires_both_inertia_and_current_cooling():
    model = RoomModel()
    point = Reading(10 * DAY, 20.9, 21, True, outdoor=1)
    for i in range(5):
        model.history["peaks"].append(dict(time=i, lag=20, gain=0.4))
        model.history["cooling"].append(dict(time=i, air=21, outdoor=1, rate=0.6))
    assert model.can_coast(point, 20 * 60)
    assert not model.can_coast(point, 21 * 60)
    assert not model.can_coast(point, 5 * 60)
    assert not model.can_coast(Reading(10 * DAY, 20.9, 21, True), 20 * 60)
    assert not model.can_coast(Reading(10 * DAY, 20.9, 21, False, outdoor=1), 20 * 60)
    assert not model.can_coast(Reading(10 * DAY, 20.5, 21, True, outdoor=1), 20 * 60)
    assert not model.can_coast(Reading(10 * DAY, 20.9, 21, True, outdoor=-20), 20 * 60)
    peak = model.history["peaks"].pop()
    assert not model.can_coast(point, 20 * 60)
    model.history["peaks"].append(peak)
    model.history["cooling"].pop()
    assert not model.can_coast(point, 20 * 60)


@pytest.mark.asyncio
async def test_only_advance_a_scheduled_drop_in_auto(conditions_hass):
    hass = conditions_hass
    config = settings()
    r = config["rooms"][0]
    r.update(delay=0, rules=room(0)["rules"][:1])
    r["plans"][0]["week"][0].append(dict(start=480, end=1440, target="idle"))
    r["prestop"] = 1
    with pytest.raises(ValueError):
        validate(config)
    r["prestop"] = True
    assert _parse(export_yaml(config)) == config
    set_state = hass.states.async_set
    set_state("input_select.mode", "Présent")
    set_state("binary_sensor.window", "off")
    set_state("switch.plug_0", "off")
    p = Planner(config, r)
    await p.prepare(hass)

    def at(minutes, forced=None):
        def stop(room, stamp, change, target, following):
            assert change == DUE + timedelta(hours=1)
            assert target == 21 and following == 18
            return True

        return p.evaluate(
            DUE + timedelta(minutes=minutes), hass.states.get, forced, stop=stop
        )

    try:
        assert at(-10)[0]["source"] == "gap"
        assert at(29)[0]["target"] == 21
        status, slot, deadline = at(30)
        assert slot == "home" and p.explain()["planned"] == 21
        assert status["source"] == "prestop" and status["target"] == 18
        assert status["command"] == {"hvac_mode": "heat", "temperature": 18}
        assert deadline == (DUE + timedelta(minutes=35)).timestamp()
        assert at(60)[0]["source"] == "schedule"
        assert at(45, "home")[0]["source"] == "forced"
        set_state("input_select.mode", "Nuit")
        assert at(45)[0]["source"] == "night"
        set_state("input_select.mode", "Absent")
        assert at(45)[0]["source"] == "away"
        set_state("input_select.mode", "Présent")
        set_state("switch.plug_0", "on")
        assert at(45)[0]["source"] == "rule"
        set_state("switch.plug_0", "off")
        set_state("binary_sensor.window", "on")
        assert at(45)[0]["target"] == "off"
        set_state("binary_sensor.window", "off")
        del r["prestop"]
        assert at(45)[0]["target"] == 21
    finally:
        p.conditions.close()


def seed_coasting(model):
    for i in range(5):
        model.history["peaks"].append(dict(time=i, lag=20, gain=0.5))
        model.history["cooling"].append(dict(time=i, air=21, outdoor=1, rate=0.4))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("drop", "expires", "expected"),
    [
        pytest.param(False, True, 18, id="preheat-expired"),
        pytest.param(False, False, 21, id="preheat-valid"),
        pytest.param(True, True, 21, id="prestop-expired"),
        pytest.param(True, False, 18, id="prestop-valid"),
    ],
)
async def test_anticipation_checks_the_variant_at_the_deadline(
    conditions_hass, drop, expires, expected
):
    """The variant depends only on the fully predictable standard schedule."""
    config = settings()
    config["common_rules"] = []
    room = config["rooms"][0]
    room.update(contacts=[], preheat=not drop, prestop=drop)
    fallback = "home" if drop else "idle"
    variant = [
        dict(start=0, end=420, target="home" if drop else "idle"),
        dict(start=420, end=480, target="idle" if drop else "home"),
    ]
    room["plans"][0]["week"][0] = [
        dict(start=0, end=420, target="night"),
        dict(start=420, end=480, target=fallback if expires else "night"),
    ]
    room["plans"].append(
        {
            "name": "Spécial",
            "conditions": [
                {
                    "condition": "state",
                    "entity_id": "schedule.internal",
                    "attribute": "target",
                    "state": "night",
                }
            ],
            "week": [variant] + [[] for _ in range(6)],
        }
    )
    validate(config)
    planner = Planner(config, room)
    await planner.prepare(conditions_hass)
    model = RoomModel()
    for i in range(5):
        rise(model, i, 45)
    seed_coasting(model)
    comfort = Comfort()

    def predict(room, stamp, due, target, limit):
        return comfort.plan(
            stamp,
            due,
            target,
            limit,
            lambda: model.predict(Reading(stamp, 19, target, False)),
        )

    def stop(room, stamp, change, target, following):
        return model.can_coast(
            Reading(stamp, 20.9, target, True, 1), change.timestamp() - stamp
        )

    def at(instant):
        return planner.evaluate(
            instant, conditions_hass.states.get, predict=predict, stop=stop
        )[0]

    try:
        before = at(DUE - timedelta(minutes=15 if drop else 30))
        assert before["plan"] == "Spécial"
        assert planner.explain()["variants"] == [-1]
        after = at(DUE)
        assert after["plan"] == ("Standard" if expires else "Spécial")
        assert after["target"] == expected
        assert before["target"] == after["target"]
    finally:
        planner.conditions.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("probe", ["sensor.wall", ""])
async def test_live_prestop_holds_after_echo_and_restores_comfort(
    climate_server, probe
):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    r, other = setup_rooms(hass)[:2]
    other["rules"] = []
    key, climate = r["id"], r["climate"]
    r.update(prestop=True, rules=[], temperature_sensor=probe)
    now = dt_util.now()
    due = now + timedelta(minutes=15)
    end = due.hour * 60 + due.minute
    week = [[] for _ in range(7)]
    if due.date() != now.date():
        week[now.weekday()] = [{"start": 0, "end": 1440, "target": "home"}]
    if end:
        week[due.weekday()] = [{"start": 0, "end": end, "target": "home"}]
    week[due.weekday()].append(dict(start=end, end=1440, target="idle"))
    r["plans"][0]["week"] = week
    attrs = {
        **hass.states.get(climate).attributes,
        "temperature": 21,
        "hvac_action": "heating",
    }

    def ambient(value):
        if probe:
            hass.states.async_set(probe, str(value))
        else:
            hass.states.async_set(
                climate,
                "heat",
                dict(hass.states.get(climate).attributes, current_temperature=value),
            )

    attrs["current_temperature"] = 20.9
    hass.states.async_set(climate, "heat", attrs)
    ambient(20.9)
    hass.states.async_set("sensor.garden", "1")
    await manager.replace(
        0,
        {
            **manager.config,
            "outdoor_temperature_sensor": "sensor.garden",
            "rooms": [r, other],
        },
    )
    await hass.async_block_till_done()
    orders = []

    async def record(call):
        orders.append(call.data["temperature"])

    hass.services.async_register("climate", "set_temperature", record)
    model = manager.learning.models[key]
    assert manager.ctrl.status[key]["source"] == "schedule"
    seed_coasting(model)
    await manager.ctrl.async_recalculate()
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["source"] == "prestop" and orders == [18]
    await manager.ctrl.async_recalculate()
    hass.states.async_set(
        climate, "heat", dict(attrs, temperature=18, hvac_action="idle")
    )
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["source"] == "prestop" and orders == [18]
    # Replacing listeners for an unrelated edit must preserve the early drop.
    await manager.replace(
        manager.revision, {**manager.config, "rooms": [r, {**other, "name": "Chambre"}]}
    )
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["source"] == "prestop" and orders == [18]
    # A new reading must restore comfort even between two scheduled checks.
    ambient(20.8)
    await hass.async_block_till_done()
    assert orders == [18]
    ambient(20.7)
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["source"] == "schedule" and orders == [18, 21]
    hass.states.async_set(climate, "heat", attrs)
    await hass.async_block_till_done()
    ambient(20.9)
    await manager.ctrl.async_recalculate()
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["source"] == "schedule" and orders == [18, 21]
    await manager.ctrl.async_mode(key, True)
    ambient(21)
    await manager.ctrl.async_recalculate()
    await hass.async_block_till_done()
    assert manager.ctrl.status[key]["manual"] and orders == [18, 21]


@pytest.mark.asyncio
async def test_local_minimum_in_gap_does_not_create_a_scheduled_rise(conditions_hass):
    hass = conditions_hass
    config = settings()
    config["common_rules"] = []
    r = config["rooms"][0]
    r["rules"] = [
        {
            "nom": "Minimum",
            "minimum": True,
            "temperature": 18,
            "conditions": [
                {
                    "condition": "state",
                    "entity_id": "input_boolean.floor",
                    "state": "on",
                }
            ],
        }
    ]
    hass.states.async_set("binary_sensor.window", "off")
    hass.states.async_set("input_boolean.floor", "on")
    planner = Planner(config, r)
    await planner.prepare(hass)
    try:
        decision, slot, _ = planner.evaluate(
            DUE - timedelta(minutes=10),
            hass.states.get,
            predict=lambda *_: {"state": "ready"},
        )
        assert slot is None
        assert decision["target"] == 18 and "preheat" not in decision
    finally:
        planner.conditions.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("minutes", "required", "expected"),
    [(1, True, "schedule"), (5, True, "preheat"), (1, False, "preheat")],
)
async def test_preview_uses_hold_deadline_and_preserves_live_trace(
    conditions_hass, minutes, required, expected
):
    hass = conditions_hass
    r = dict(room(0), preheat=True)
    r["plans"][0]["week"][0] = [
        dict(start=0, end=420, target="idle"),
        dict(start=420, end=1440, target="home"),
    ]
    r["rules"] = [
        dict(
            nom="Minimum Éco",
            minimum=True,
            temperature=17,
            min_duration=minutes,
            conditions=[
                dict(
                    condition="state",
                    entity_id="schedule.internal",
                    attribute="target",
                    state="idle",
                )
            ],
        ),
        dict(
            nom="Interrompre",
            required=required,
            temperature=16,
            conditions=[
                dict(condition="state", entity_id="switch.missing", state="on")
            ],
        ),
    ]
    config = {"rooms": [r], "common_rules": []}
    validate(config)
    planner = Planner(config, r)
    await planner.prepare(hass)
    try:

        def at(t, forced=None):
            return planner.evaluate(
                t, hass.states.get, forced, predict=lambda *_: {"state": "ready"}
            )[0]

        before = DUE - timedelta(minutes=2)
        assert at(before)["source"] == expected
        assert planner.explain()["rules"] == [-1] and planner.local.hold == (
            0,
            before.timestamp() + minutes * 60,
        )
        hass.states.async_set("switch.missing", "off")
        assert at(before)["source"] == "preheat"
        hass.states.async_set("switch.missing", "unavailable")
        due = at(DUE, "home")
        if minutes == 1 and required:
            assert due["source"] == "pending" and due["command"] is None
        else:
            assert due["source"] == "forced"
    finally:
        planner.conditions.close()
