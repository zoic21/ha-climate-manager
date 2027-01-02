"""Scheduling and room decisions using controlled, timezone-aware inputs."""

from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.climate_manager.engine import Planner, Week
from custom_components.climate_manager.physics import ComfortEstimate
from custom_components.climate_manager.validation import validate

MONDAY = datetime(2026, 12, 21, 7, 0, tzinfo=ZoneInfo("Europe/Paris"))


def state(value, changed=MONDAY, **attrs):
    return SimpleNamespace(state=value, attributes=attrs, last_changed=changed)


def slot(start=420, end=480, target="home"):
    return {"start": start, "end": end, "target": target}


@pytest.fixture
def room():
    return {
        "id": "test",
        "name": "Bureau",
        "climate": "climate.test",
        "contacts": [],
        "delay": 2,
        "strategy": "heating",
        "profiles": {
            "home": {"name": "Confort", "temperature": 20.5, "tolerance": 0},
            "idle": {"name": "Éco", "temperature": 18, "tolerance": 0},
            "night": {"name": "Nuit", "temperature": 17, "tolerance": 0},
            "away": {"name": "Absent", "temperature": 16, "tolerance": 0},
            "vacances": {"name": "Vacances", "temperature": 15, "tolerance": 0},
            "Lecture": {"name": "Lecture", "temperature": 21, "tolerance": 0},
        },
        "plans": [
            {
                "name": "Standard",
                "conditions": [],
                "week": [[slot()], [], [], [], [], [], []],
            }
        ],
        "rules": [],
    }


@pytest.fixture
def planners():
    active = []
    yield active
    for planner in active:
        planner.conditions.close()


def mode_config(room, *, night="night", away="away"):
    """Concrete common rules as configured from the panel."""

    def rule(name, mode, target, **extra):
        return {
            "nom": name,
            "required": True,
            "targets": {room["id"]: target},
            "conditions": [
                {"condition": "state", "entity_id": "input_select.mode", "state": mode}
            ],
            **extra,
        }

    fallback = rule("Autres états", ["Présent", "Nuit", "Absent"], None)
    fallback["conditions"] = [
        {"condition": "not", "conditions": fallback["conditions"]}
    ]
    rules = [
        rule("Absence", "Absent", away, origin="away"),
        rule("Nuit", "Nuit", night, origin="night"),
        fallback,
    ]
    return {"rooms": [room], "common_rules": rules}


async def plan(room, hass, planners, **profiles):
    config = mode_config(room, **profiles)
    if not hass.states.get("input_select.mode"):
        hass.states.async_set("input_select.mode", "Présent")
    validate(config)
    planner = Planner(config, config["rooms"][0])
    planners.append(planner)
    await planner.prepare(hass)
    return planner


def test_midnight_and_sunday_wrap():
    week = Week(
        [[slot(0, 60), slot(60, 120, 21)], [], [], [], [], [], [slot(1380, 1440)]]
    )
    before = MONDAY.replace(hour=0) - timedelta(minutes=5)
    assert week.current_next(before) == ("home", MONDAY.replace(hour=1), 21)
    assert week.current_next(MONDAY.replace(hour=1)) == (
        21,
        MONDAY.replace(hour=2),
        None,
    )
    assert week.current_next(MONDAY)[0] is None
    assert Week([[]] * 7).current_next(MONDAY) == (None, None, None)


def test_dst_repeated_hour():
    week = Week([[], [], [], [], [], [], [slot(120, 150)]])
    for fold in [0, 1]:
        now = datetime(2026, 10, 25, 2, 1, tzinfo=MONDAY.tzinfo, fold=fold)
        current, upcoming, _ = week.current_next(now)
        assert current == "home"
        assert upcoming.timestamp() - now.timestamp() == 29 * 60


def test_spring_gap_skips_nonexistent_slot_and_starts_ongoing_slot_at_jump():
    now = datetime(2027, 3, 28, 1, 50, tzinfo=MONDAY.tzinfo)
    week = Week([[]] * 6 + [[slot(130, 160), slot(240, 300, "idle")]])
    assert week.current_next(now) == (None, now.replace(hour=4, minute=0), "idle")
    week = Week([[]] * 6 + [[slot(130, 240)]])
    current, at, following = week.current_next(now)
    assert (current, following) == (None, "home")
    assert at == now.replace(hour=3, minute=0)
    assert at.timestamp() - now.timestamp() == 600


def test_autumn_repeats_a_slot_and_can_change_profile_at_the_jump():
    now = datetime(2026, 10, 25, 2, 50, tzinfo=MONDAY.tzinfo)
    for start in (120, 130):
        week = Week([[]] * 6 + [[slot(start, 160)]])
        current, at, following = week.current_next(now)
        assert (current, following) == (None, "home")
        assert at.fold == 1
        assert at.timestamp() - now.timestamp() == (start - 110) * 60
        assert (
            week.current_next(at)[1].timestamp()
            == now.replace(minute=40, fold=1).timestamp()
        )


@pytest.mark.asyncio
async def test_confirmed_open_beats_missing_and_transition(
    room, conditions_hass, planners
):
    room["contacts"] = [
        "binary_sensor.bad",
        "binary_sensor.other",
        "binary_sensor.open",
    ]
    planner = await plan(room, conditions_hass, planners)
    sensors = {
        "binary_sensor.other": state("on", MONDAY - timedelta(minutes=3)),
        "binary_sensor.open": state("on", MONDAY - timedelta(minutes=2)),
    }
    earlier = MONDAY - timedelta(minutes=1)
    assert planner.evaluate(earlier, sensors.get)[0]["target"] == "off"
    sensors["binary_sensor.other"] = state("off", MONDAY - timedelta(seconds=40))
    assert planner.evaluate(MONDAY, sensors.get)[0]["target"] == "off"
    sensors["binary_sensor.open"] = state("off")
    decision, _, deadline = planner.evaluate(MONDAY, sensors.get)
    assert decision["target"] is None and decision["error"]
    assert deadline == MONDAY.timestamp() + 80
    sensors["binary_sensor.bad"] = state("off")
    sensors["input_select.mode"] = state("Présent")
    decision, _, _ = planner.evaluate(MONDAY + timedelta(minutes=2), sensors.get)
    assert decision["target"] == 20.5


@pytest.mark.asyncio
async def test_window_deadlines_and_initial_readings(room, conditions_hass, planners):
    a, b = room["contacts"] = ["binary_sensor.a", "binary_sensor.b"]
    planner = await plan(room, conditions_hass, planners)
    sensors = {"input_select.mode": state("Présent"), a: state("off")}

    def at(seconds):
        return MONDAY + timedelta(seconds=seconds)

    def decision(seconds):
        return planner.evaluate(at(seconds), sensors.get)[0]

    sensors[b] = state("unavailable")
    assert decision(0)["error"] == f"Contact indisponible · {b}"
    assert decision(0)["error_code"] == "contact_unavailable"
    sensors[b] = state("off", at(10))
    assert decision(10)["target"] == 20.5
    assert decision(11)["wait_until"] is None

    sensors[a] = state("on", at(15))
    sensors[b] = state("on", at(25))
    assert decision(30)["wait_until"] == at(135).timestamp()
    assert decision(30)["contact"] == f"Ouverture · {a}"
    assert decision(30)["error_code"] is None
    assert decision(30)["target"] == 20.5
    assert not planner.explain()["closed"]
    assert decision(134)["command"] is None
    assert decision(135)["target"] == "off"
    assert decision(135)["wait_until"] is None
    sensors[a] = state("off", at(140))
    assert decision(140)["wait_until"] == at(145).timestamp()
    assert decision(140)["target"] == "off"
    assert decision(140)["window"] == {"name": b, "open": True}
    assert decision(145)["target"] == "off"
    sensors[b] = state("off", at(160))
    assert decision(160)["wait_until"] == at(280).timestamp()
    assert decision(160)["contact"] == f"Fermeture · {b}"
    assert decision(160)["window"] == {"name": b, "open": False}
    assert decision(279)["command"] is None
    assert decision(280)["target"] == 20.5
    assert decision(280)["window"] is None
    assert planner.explain()["closed"]


@pytest.mark.asyncio
async def test_brief_opening_does_not_restart_another_timer(
    room, conditions_hass, planners
):
    a, b = room["contacts"] = ["binary_sensor.a", "binary_sensor.b"]
    planner = await plan(room, conditions_hass, planners)
    sensors = {"input_select.mode": state("Présent"), a: state("on"), b: state("off")}

    def at(seconds):
        return MONDAY + timedelta(seconds=seconds)

    def decision(seconds):
        return planner.evaluate(at(seconds), sensors.get)[0]

    assert decision(0)["wait_until"] == at(120).timestamp()
    sensors[b] = state("on", at(50), friendly_name="Baie du séjour")
    assert decision(50)["contact"] == f"Ouverture · {a}"
    sensors[a] = state("off", at(119))
    pending = decision(119)
    assert pending["contact"] == "Ouverture · Baie du séjour"
    assert pending["wait_until"] == at(170).timestamp()
    assert pending["source"] == "schedule" and pending["profile"] == "home"
    assert pending["target"] == 20.5 and pending["command"] is None
    sensors[b] = state("off", at(169))
    resumed = decision(169)
    assert resumed["contact"] is resumed["wait_until"] is resumed["error"] is None
    assert resumed["command"]["temperature"] == 20.5


@pytest.mark.asyncio
async def test_contact_outage_preserves_confirmed_state(
    room, conditions_hass, planners
):
    window = "binary_sensor.window"
    room["contacts"] = [window]
    planner = await plan(room, conditions_hass, planners)
    sensors = {"input_select.mode": state("Présent")}

    def read(seconds, value):
        now = MONDAY + timedelta(seconds=seconds)
        sensors[window] = state(value, now)
        return planner.evaluate(now, sensors.get)[0]

    assert read(0, "off")["target"] == 20.5
    assert read(1, "unavailable")["command"] is None
    assert read(2, "off")["wait_until"] is None
    assert read(3, "unknown")["error"] == f"Contact indisponible · {window}"
    assert read(4, "on")["wait_until"] == MONDAY.timestamp() + 124
    assert (
        planner.evaluate(MONDAY + timedelta(seconds=124), sensors.get)[0]["target"]
        == "off"
    )
    assert read(125, "unavailable")["command"] is None
    closing = read(126, "off")
    assert closing["wait_until"] == MONDAY.timestamp() + 246
    assert closing["target"] == "off" and closing["command"] is None
    assert read(130, "on")["target"] == "off"
    assert read(131, "off")["wait_until"] == MONDAY.timestamp() + 251


@pytest.mark.asyncio
async def test_conditional_week_and_first_minimum(room, conditions_hass, planners):
    variant = deepcopy(room["plans"][0])
    variant.update(
        name="Repos",
        conditions=[
            {
                "condition": "calendar.is_event_active",
                "target": {"entity_id": "calendar.holiday"},
            }
        ],
    )
    variant["week"][0][0]["target"] = "Lecture"
    room["plans"].append(variant)
    room["rules"] = [
        {
            "nom": "Séchage",
            "conditions": [
                {
                    "condition": "numeric_state",
                    "entity_id": "sensor.hum",
                    "above": "input_number.limit",
                }
            ],
            "temperature": 19,
            "minimum": True,
        },
        {
            "nom": "Prise",
            "conditions": [{"condition": "switch.is_on", "entity_id": "switch.plug"}],
            "profil": "home",
        },
    ]
    planner = await plan(room, conditions_hass, planners)
    sensors = {
        "input_select.mode": state("Présent"),
        "calendar.holiday": state("on"),
        "sensor.hum": state("58"),
        "input_number.limit": state("57"),
        "switch.plug": state("on"),
    }
    hass = conditions_hass
    for key, value in sensors.items():
        hass.states.async_set(key, value.state)
    assert set(sensors) <= planner.entities
    decision, _, _ = planner.evaluate(MONDAY, hass.states.get)
    assert (decision["plan"], decision["source"], decision["target"]) == (
        "Repos",
        "schedule",
        21,
    )
    after = MONDAY + timedelta(hours=2)
    assert planner.evaluate(after, hass.states.get)[0]["rule"] == "Séchage"
    hass.states.async_set("sensor.hum", "57")
    assert planner.evaluate(after, hass.states.get)[0]["rule"] == "Prise"


@pytest.mark.asyncio
async def test_internal_target_time_and_nested_groups(
    room, conditions_hass, planners, monkeypatch
):
    room["plans"][0]["week"][0].append(slot(480, 900, "idle"))
    room["rules"] = [
        {
            "nom": "Vacances scolaires",
            "profil": "home",
            "conditions": [
                {
                    "condition": "state",
                    "entity_id": "schedule.internal",
                    "attribute": "target",
                    "state": "idle",
                },
                {
                    "condition": "time",
                    "weekday": ["mon", "wed"],
                    "after": "08:00",
                    "before": "12:02:10",
                },
                {
                    "not": [
                        {
                            "or": [
                                {
                                    "condition": "state",
                                    "entity_id": "input_boolean.absent",
                                    "state": "on",
                                },
                                {
                                    "condition": "state",
                                    "entity_id": "sensor.user",
                                    "attribute": "busy",
                                    "state": True,
                                },
                            ]
                        }
                    ]
                },
            ],
        }
    ]
    planner = await plan(room, conditions_hass, planners)
    hass = conditions_hass
    hass.states.async_set("input_select.mode", "Présent")
    hass.states.async_set("input_boolean.absent", "off")
    now = MONDAY.replace(hour=12)
    monkeypatch.setattr("homeassistant.util.dt.now", lambda: now)
    assert planner.evaluate(now, hass.states.get)[0]["target"] == 18
    hass.states.async_set("sensor.user", "ok", {"busy": False})
    decision, _, wake = planner.evaluate(now, hass.states.get)
    assert decision["rule"] == "Vacances scolaires"
    assert wake == now.timestamp() + 130
    now += timedelta(seconds=130)
    assert planner.evaluate(now, hass.states.get)[0]["target"] == 18
    assert "schedule.internal" not in planner.entities


@pytest.mark.parametrize(
    "invalid",
    [
        {"condition": "template", "value_template": "{{ broken"},
        {"condition": "numeric_state", "entity_id": "sensor.bad", "above": "nan"},
        {"condition": "time", "before": "28:00"},
        {"condition": "time", "weekday": "monday"},
        {"not": []},
        {
            "condition": "state",
            "entity_id": "sensor.bad",
            "state": "on",
            "for": "invalid",
        },
    ],
)
@pytest.mark.asyncio
async def test_bad_rule_never_degrades_into_match(
    room, conditions_hass, planners, invalid
):
    room["rules"] = [
        {"nom": "Erreur", "temperature": 20, "conditions": [{"or": [invalid]}]}
    ]
    with pytest.raises(ValueError):
        await plan(room, conditions_hass, planners)


@pytest.mark.parametrize(
    "bad",
    [
        slot(470, 500),
        slot(490, 490),
        slot(500, 1441),
        slot(500, 530, True),
        slot(500, 530, "Absent"),
        slot(500, 530, 20.25),
    ],
)
@pytest.mark.asyncio
async def test_bad_slot(room, conditions_hass, planners, bad):
    room["plans"][0]["week"][0].append(bad)
    with pytest.raises(ValueError):
        await plan(room, conditions_hass, planners)


@pytest.mark.asyncio
async def test_explanation_respects_short_circuit_and_cache(
    room, conditions_hass, planners
):
    hass = conditions_hass
    hass.states.async_set("input_select.mode", "Présent")
    hass.states.async_set("sensor.humidity", "55")
    internal = {
        "condition": "state",
        "entity_id": "schedule.internal",
        "attribute": "target",
        "state": "home",
    }
    humidity = {
        "condition": "numeric_state",
        "entity_id": "sensor.humidity",
        "above": 60,
    }
    room["rules"] = [
        {"nom": "Priorité", "temperature": 22, "conditions": [internal, humidity]},
        {
            "nom": "Plancher",
            "temperature": 19,
            "minimum": True,
            "conditions": [internal],
        },
        {"nom": "Ignorée", "temperature": 23, "conditions": [internal]},
    ]
    planner = await plan(room, hass, planners)
    get = hass.states.get
    for _ in range(2):
        result, _, _ = planner.evaluate(MONDAY, get)
        assert result["rule"] is None
        before = planner.explain()
        assert before["rules"] == [1, -1]
        assert before["planned"] == 20.5 and before["common"] == [0, 0, 0]
    hass.states.async_set("sensor.humidity", "65")
    planner.evaluate(MONDAY, get)
    assert planner.explain()["rules"] == [-1]
    assert before["rules"] == [1, -1]
    hass.states.async_set("sensor.humidity", "unavailable")
    planner.evaluate(MONDAY, get)
    assert planner.explain()["rules"] == [-2, -1]
    planner.evaluate(MONDAY.replace(hour=10), get)
    assert planner.explain()["slot"] is None
    assert planner.explain()["planned"] is None
    assert planner.explain()["rules"] == [-3, -3, -3]
    hass.states.async_set("sensor.humidity", "65")
    planner.evaluate(MONDAY, get)
    assert planner.explain()["rules"] == [-1]


@pytest.mark.parametrize(
    "invalid",
    [
        20,
        {"temperature": 20},
        {"temperature": 20, "tolerance": True},
        {"temperature": 20, "tolerance": -0.5},
        {"temperature": 20, "tolerance": 0.25},
        {"temperature": 24.5, "tolerance": 1},
        {"temperature": 10, "tolerance": 0.5},
        {"temperature": True, "tolerance": 0},
        {"temperature": 20.25, "tolerance": 0},
        {"temperature": 26, "tolerance": 0},
        {"temperature": 20, "tolerance": 0, "fan_mode": "auto"},
        {"temperature": 20, "tolerance": 0, "icon": "pas une icône"},
        {"temperature": 20, "tolerance": 0, "color": "url(logo.png)"},
        {"temperature": 20, "tolerance": 0, "color": [1, 2, 3]},
    ],
)
def test_reject_unsupported_profile(room, invalid):
    if isinstance(invalid, dict):
        invalid = {"name": "Confort", **invalid}
    room["profiles"]["home"] = invalid
    with pytest.raises(ValueError, match="Profil invalide"):
        validate({"common_rules": [], "rooms": [room]})


@pytest.mark.asyncio
async def test_one_shared_profile_without_any_builtins(room, conditions_hass, planners):
    room["profiles"] = {"p": {"name": "Repos", "temperature": 17.5, "tolerance": 0}}
    room["plans"][0]["week"][0] = [slot(target=21)]
    planner = await plan(room, conditions_hass, planners, night="p", away="p")
    sensors = {"input_select.mode": state("Présent")}
    decision, raw, _ = planner.evaluate(MONDAY, sensors.get)
    assert (raw, decision["profile"], decision["target"]) == (21, "fixed", 21)
    assert (decision["next_profile"], decision["next_target"]) == (None, None)
    for mode, source in [
        ("Présent", "gap"),
        ("Nuit", "night"),
        ("Absent", "away"),
    ]:
        conditions_hass.states.async_set("input_select.mode", mode)
        sensors["input_select.mode"] = state(mode)
        decision, raw, _ = planner.evaluate(MONDAY.replace(hour=9), sensors.get)
        assert raw is None and planner.explain()["slot"] is None
        assert planner.explain()["planned_name"] is None
        if source == "gap":
            assert decision["source"] == "gap"
            assert (
                decision["target"] is decision["profile"] is decision["command"] is None
            )
            continue
        assert (decision["source"], decision["profile"], decision["target"]) == (
            source,
            "p",
            17.5,
        )


@pytest.mark.parametrize(
    "change",
    [
        lambda r: r["profiles"].clear(),
        lambda r: r["profiles"]["home"].update(name="ÉCO"),
        lambda r: r["profiles"]["home"].update(name="  "),
        lambda r: r["profiles"]["home"].pop("name"),
        lambda r: r.update(assignments={"idle": "idle"}),
    ],
)
def test_invalid_profile_mapping(room, change):
    change(room)
    with pytest.raises(ValueError):
        validate({"common_rules": [], "rooms": [room]})


@pytest.mark.asyncio
async def test_unknown_profile_in_nested_schedule_condition(
    room, conditions_hass, planners
):
    room["rules"] = [
        {
            "nom": "Télétravail",
            "profil": "home",
            "conditions": [
                {
                    "or": [
                        {
                            "condition": "state",
                            "entity_id": ["schedule.internal"],
                            "attribute": "target",
                            "state": ["idle", "deleted"],
                        }
                    ]
                }
            ],
        }
    ]
    with pytest.raises(ValueError, match="Profil de planning inconnu"):
        await plan(room, conditions_hass, planners)


def drying(**options):
    return {
        "nom": "Séchage",
        "temperature": 19,
        "minimum": True,
        "conditions": [
            {"condition": "numeric_state", "entity_id": "sensor.humidity", "above": 57}
        ],
        **options,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize("required", [False, True])
async def test_local_unavailable_after_min_duration(
    room, conditions_hass, planners, required
):
    hass = conditions_hass
    room["rules"] = [
        drying(required=required, min_duration=2, temperature=22),
        drying(
            nom="Autre",
            minimum=False,
            temperature=17,
            conditions=[
                {
                    "condition": "state",
                    "entity_id": "input_select.mode",
                    "state": "Présent",
                }
            ],
        ),
    ]
    planner = await plan(room, hass, planners)

    def at(minutes, value):
        hass.states.async_set("sensor.humidity", value)
        return planner.evaluate(MONDAY + timedelta(minutes=minutes), hass.states.get)[0]

    assert at(0, "66")["target"] == 22
    assert at(1, "unavailable")["target"] == 22
    assert planner.explain()["rules"] == [-6]
    result = at(2, "unavailable")
    if required:
        assert result["error"] and result["command"] is result["target"] is None
        assert planner.explain()["rules"] == [-2]
    else:
        assert not result["error"] and result["target"] == 17
        assert planner.explain()["rules"] == [-2, -1]
    assert at(4, "55")["target"] == 17
    assert at(5, "66")["target"] == 22


@pytest.mark.parametrize("flag", ["enabled", "required"])
def test_local_rule_flags_are_booleans(room, flag):
    room["rules"] = [drying(**{flag: 1})]
    with pytest.raises(ValueError, match="Option de règle"):
        validate({"rooms": [room], "common_rules": []})


@pytest.mark.asyncio
async def test_humidity_threshold(room, conditions_hass, planners):
    hass = conditions_hass
    room["rules"] = [drying()]
    room["plans"][0]["week"][0].append(slot(480, 1440, "idle"))
    room["profiles"]["idle"]["temperature"] = 18.5
    planner = await plan(room, hass, planners)
    hass.states.async_set("input_select.mode", "Présent")
    for minute, value in enumerate([61] * 60 + [57, 58] * 5 + ["unavailable", 61]):
        hass.states.async_set("sensor.humidity", str(value))
        now = MONDAY.replace(hour=10) + timedelta(minutes=minute)
        result, _, _ = planner.evaluate(now, hass.states.get)
        assert result["target"] == (19 if value in (58, 61) else 18.5)


@pytest.mark.asyncio
async def test_drying_min_duration_from_first_match(room, conditions_hass, planners):
    hass = conditions_hass
    room["rules"] = [drying(min_duration=10)]
    room["plans"][0]["week"][0].append(slot(480, 1440, "idle"))
    planner = await plan(room, hass, planners)
    hass.states.async_set("input_select.mode", "Présent")
    start = MONDAY.replace(hour=10)

    def check(seconds, humidity, code, target, due=None):
        hass.states.async_set("sensor.humidity", str(humidity))
        result, _, deadline = planner.evaluate(
            start + timedelta(seconds=seconds), hass.states.get
        )
        assert planner.explain()["rules"] == [code]
        assert result["target"] == target
        if due is not None:
            assert deadline == start.timestamp() + due

    check(0, "unavailable", -2, 18)
    check(10, 61, -1, 19)
    check(130, 55, -5, 19, 610)
    check(300, 61, -1, 19)
    check(400, "unknown", -6, 19, 610)
    check(609, 55, -5, 19, 610)
    check(610, 55, 0, 18)
    # A new activation starts a fresh interval. A continuous match beyond
    # its minimum never restarts the hold, even after several recalculations.
    check(700, 61, -1, 19)
    check(1300, 61, -1, 19)
    check(2420, 61, -1, 19)
    check(2500, 55, 0, 18)
    check(2510, 61, -1, 19)
    check(2511, "unavailable", -6, 19, 3110)
    check(3110, "unavailable", -2, 18)


@pytest.mark.asyncio
async def test_min_duration_with_fallback(room, conditions_hass, planners):
    hass = conditions_hass
    room["rules"] = [
        drying(min_duration=2),
        {
            "nom": "Repli",
            "temperature": 17,
            "conditions": [
                {
                    "condition": "state",
                    "entity_id": "input_select.mode",
                    "state": "Présent",
                }
            ],
        },
    ]
    planner = await plan(room, hass, planners)
    hass.states.async_set("input_select.mode", "Présent")
    for minute, value, target in [
        (0, 61, 19),
        (1, "unavailable", 19),
        (2, 57, 17),
        (3, 56, 17),
    ]:
        hass.states.async_set("sensor.humidity", str(value))
        result, _, _ = planner.evaluate(
            MONDAY.replace(hour=10, minute=minute), hass.states.get
        )
        assert result["target"] == target
    assert planner.explain()["rules"] == [0, -1]


@pytest.mark.asyncio
async def test_window_overrides_held_rule(room, conditions_hass, planners):
    hass = conditions_hass
    room.update(
        rules=[drying(min_duration=10)], contacts=["binary_sensor.window"], delay=0
    )
    planner = await plan(room, hass, planners)
    hass.states.async_set("input_select.mode", "Présent")
    hass.states.async_set("binary_sensor.window", "off", timestamp=MONDAY.timestamp())
    hass.states.async_set("sensor.humidity", "61")
    now = MONDAY.replace(hour=10)
    assert planner.evaluate(now, hass.states.get)[0]["target"] == 19
    hass.states.async_set("sensor.humidity", "unavailable")
    assert planner.evaluate(now, hass.states.get)[0]["target"] == 19
    hass.states.async_set("binary_sensor.window", "on", timestamp=MONDAY.timestamp())
    assert planner.evaluate(now, hass.states.get)[0]["source"] == "window"
    hass.states.async_set("binary_sensor.window", "off", timestamp=MONDAY.timestamp())
    assert planner.evaluate(now, hass.states.get)[0]["command"] is None


@pytest.mark.parametrize("bad", [-1, 1441, 0.5, True, "5"])
def test_invalid_min_duration(room, bad):
    room["rules"] = [drying(min_duration=bad)]
    with pytest.raises(ValueError, match="Durée minimale"):
        validate({"common_rules": [], "rooms": [room]})


@pytest.mark.asyncio
async def test_min_duration_intercepts_preheat_until_expiry(
    room, conditions_hass, planners
):
    hass = conditions_hass
    room.update(preheat=True, rules=[drying(min_duration=5, temperature=22)])
    room["plans"][0]["week"][0].insert(0, slot(0, 420, "idle"))
    planner = await plan(room, hass, planners)
    hass.states.async_set("input_select.mode", "Présent")

    def before(minutes, humidity):
        hass.states.async_set("sensor.humidity", str(humidity))
        result, _, _ = planner.evaluate(
            MONDAY - timedelta(minutes=minutes),
            hass.states.get,
            predict=lambda *_: {"state": "ready"},
        )
        return result["target"]

    assert before(25, 55) == 20.5
    assert before(24, 61) == 22
    assert planner.explain()["rules"] == [-1]
    assert before(23, 55) == 22
    assert planner.explain()["rules"] == [-5]
    assert before(20, 55) == 22
    assert before(19, 55) == 20.5
    assert before(16, 61) == 22
    assert before(15, 61) == 22


@pytest.mark.asyncio
async def test_no_thermal_lead_to_or_from_a_gap(room, conditions_hass, planners):
    room.update(preheat=True, prestop=True)
    planner = await plan(room, conditions_hass, planners)

    def unexpected(*args):
        pytest.fail("A free interval is not a temperature change")

    for minutes, expected in [(-10, None), (45, 20.5), (60, None)]:
        result, _, _ = planner.evaluate(
            MONDAY + timedelta(minutes=minutes),
            conditions_hass.states.get,
            predict=unexpected,
            stop=unexpected,
        )
        assert result["target"] == expected
        if expected is None:
            assert not result["error"] and result["command"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("common", [False, True])
async def test_weather_changes_respect_rules_and_manual_reference(
    room, conditions_hass, planners, common
):
    hass = conditions_hass
    room["profiles"]["home"]["tolerance"] = 1
    config = {"common_rules": [], "rooms": [room]}
    floor = drying(temperature=20.5)
    if common:
        floor["targets"] = {room["id"]: floor.pop("temperature")}
        config["common_rules"].append(floor)
    else:
        room["rules"].append(floor)
    validate(config)
    hass.states.async_set("sensor.humidity", "40")
    planner = Planner(config, room)
    planners.append(planner)
    await planner.prepare(hass)
    samples = []

    def sunny(room, stamp, base):
        samples.append(stamp)
        return ComfortEstimate(solar=1)

    def evaluate(minute, forced=None):
        return planner.evaluate(
            MONDAY + timedelta(minutes=minute), hass.states.get, forced, adapt=sunny
        )[0]

    for minute in range(16):
        status = evaluate(minute)
        assert planner.auto_target == 20.5
        assert status["target"] == (20.5 if minute < 15 else 20)
    assert len(samples) == 4
    assert status["correction_reason"] == "Apport solaire"
    hass.states.async_set("sensor.humidity", "65")
    assert evaluate(16)["target"] == 20.5
    assert evaluate(17, "night")["target"] == 17
    assert evaluate(18)["target"] == 20.5
    assert evaluate(60)["source"] in ("common", "rule")
    assert planner.adaptive is None


@pytest.mark.asyncio
async def test_weather_never_adjusts_fixed_setpoints_or_creates_a_scheduled_rise(
    room, conditions_hass, planners
):
    room["profiles"]["home"]["tolerance"] = 0.5
    room["preheat"] = True
    room["plans"][0]["week"][0].append(slot(480, 540, 20.5))
    planner = await plan(room, conditions_hass, planners)

    def unexpected(*_):
        pytest.fail("No anticipation or adjustment expected")

    for minute in range(0, 60, 5):
        status, _, _ = planner.evaluate(
            MONDAY + timedelta(minutes=minute),
            conditions_hass.states.get,
            predict=unexpected,
            adapt=lambda *_: ComfortEstimate(solar=1),
        )
    assert status["target"] == 20
    status, _, _ = planner.evaluate(
        MONDAY + timedelta(minutes=60), conditions_hass.states.get, adapt=unexpected
    )
    assert status["profile"] == "fixed" and status["target"] == 20.5
    assert planner.adaptive is None
