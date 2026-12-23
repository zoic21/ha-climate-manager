"""Scheduling and room decisions using controlled, timezone-aware inputs."""

from copy import deepcopy
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from custom_components.climate_manager.engine import Planner, Week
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
        "simulation": True,
        "contacts": [],
        "delay": 2,
        "profiles": {
            "home": 20.5,
            "idle": 18,
            "night": 17,
            "away": 16,
            "vacances": 15,
            "Lecture": 21,
        },
        "advance": 3.5,
        "plans": [
            {
                "name": "Standard",
                "conditions": [],
                "week": [[slot()], [], [], [], [], [], []],
            }
        ],
        "rules": [],
    }


def plan(room):
    config = {
        "mode_entity": "input_select.mode",
        "return_entity": "input_datetime.back",
        "rooms": [room],
    }
    validate(config)
    return Planner(config, room)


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


def test_vacation_anticipation_and_away(room):
    planner = plan(room)
    end = MONDAY + timedelta(hours=3.5)
    sensors = {
        "input_select.mode": state("Absent"),
        "input_datetime.back": state(
            "2026-12-21 10:30:00",
            has_date=True,
            has_time=True,
            timestamp=end.timestamp(),
        ),
    }
    for when, source, target in [
        (MONDAY - timedelta(seconds=1), "vacation", 15),
        (MONDAY, "anticipation", 20.5),
        (MONDAY + timedelta(hours=1), "anticipation", 18),
        (end, "away", 16),
    ]:
        decision, _, _ = planner.evaluate(when, sensors.get)
        assert (decision["source"], decision["target"]) == (source, target)
    sensors["input_datetime.back"] = state("unavailable")
    assert planner.evaluate(MONDAY, sensors.get)[0]["source"] == "away"
    sensors["input_select.mode"] = state("Nuit")
    assert planner.evaluate(MONDAY, sensors.get)[0]["target"] == 17


def test_confirmed_open_beats_missing_and_transition(room):
    room["contacts"] = [
        "binary_sensor.bad",
        "binary_sensor.other",
        "binary_sensor.open",
    ]
    planner = plan(room)
    sensors = {
        "binary_sensor.other": state("off", MONDAY - timedelta(seconds=40)),
        "binary_sensor.open": state("on", MONDAY - timedelta(minutes=2)),
    }
    assert planner.evaluate(MONDAY, sensors.get)[0]["target"] == "off"
    sensors["binary_sensor.open"] = state("off")
    decision, _, deadline = planner.evaluate(MONDAY, sensors.get)
    assert decision["target"] is None and decision["error"]
    assert deadline == MONDAY.timestamp() + 80
    sensors["binary_sensor.bad"] = state("off")
    sensors["input_select.mode"] = state("Présent")
    decision, _, _ = planner.evaluate(MONDAY + timedelta(minutes=2), sensors.get)
    assert decision["target"] == 20.5


def test_conditional_week_and_first_minimum(room):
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
    planner = plan(room)
    sensors = {
        "input_select.mode": state("Présent"),
        "calendar.holiday": state("on"),
        "sensor.hum": state("58"),
        "input_number.limit": state("57"),
        "switch.plug": state("on"),
    }
    assert set(sensors) <= planner.entities
    decision, _, _ = planner.evaluate(MONDAY, sensors.get)
    assert (decision["plan"], decision["source"], decision["target"]) == (
        "Repos",
        "schedule",
        21,
    )
    after = MONDAY + timedelta(hours=2)
    assert planner.evaluate(after, sensors.get)[0]["rule"] == "Séchage"
    sensors["sensor.hum"] = state("57")
    assert planner.evaluate(after, sensors.get)[0]["rule"] == "Prise"


def test_internal_target_time_and_nested_groups(room):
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
    planner = plan(room)
    sensors = {
        "input_select.mode": state("Présent"),
        "input_boolean.absent": state("off"),
    }
    now = MONDAY.replace(hour=12)
    assert planner.evaluate(now, sensors.get)[0]["target"] == 18
    sensors["sensor.user"] = state("ok", busy=False)
    decision, _, wake = planner.evaluate(now, sensors.get)
    assert decision["rule"] == "Vacances scolaires"
    assert wake == now.timestamp() + 130
    assert (
        planner.evaluate(now + timedelta(seconds=130), sensors.get)[0]["target"] == 18
    )
    assert "schedule.internal" not in planner.entities


@pytest.mark.parametrize(
    "invalid",
    [
        {"condition": "template", "value_template": "{{ true }}"},
        {"condition": "numeric_state", "entity_id": "sensor.bad", "above": "nan"},
        {"condition": "time", "before": "28:00"},
        {"condition": "time", "weekday": "monday"},
        {"not": []},
        {
            "condition": "state",
            "entity_id": "sensor.bad",
            "state": "on",
            "for": "00:00:12",
        },
    ],
)
def test_bad_rule_never_degrades_into_match(room, invalid):
    room["rules"] = [
        {"nom": "Erreur", "temperature": 20, "conditions": [{"or": [invalid]}]}
    ]
    with pytest.raises(ValueError):
        plan(room)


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
def test_bad_slot(room, bad):
    room["plans"][0]["week"][0].append(bad)
    with pytest.raises(ValueError):
        plan(room)
