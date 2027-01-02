"""Optional integration with Alert Manager and transactional room edits."""

import pytest
from benchmark_conditions import room, setup_rooms

from custom_components.climate_manager.references import REGISTRY, _fields


def test_reference_scope():
    office = room(0)
    office.update(
        contacts=["binary_sensor.window"],
        temperature_sensor="sensor.wall",
        humidity_sensor="sensor.air",
    )
    office["plans"].append(
        {
            "name": "Weekend",
            "conditions": [{"condition": "time", "before": "input_datetime.end"}],
        }
    )
    config = {
        "rooms": [office],
        "outdoor_temperature_sensor": "sensor.outdoor",
        "solar_irradiance_sensor": "sensor.sunlight",
        "common_rules": [
            {
                "nom": "sensor.not_a_reference",
                "conditions": [
                    {
                        "condition": "switch.is_on",
                        "target": {"entity_id": ["switch.guest"]},
                        "alias": "sensor.skip",
                    }
                ],
            }
        ],
        "vacation": {
            "return_entity": "input_datetime.return",
            "conditions": [
                {
                    "or": [
                        {
                            "condition": "state",
                            "entity_id": "input_select.mode",
                            "state": "sensor.skip",
                        },
                        "{{ is_state('binary_sensor.away', 'on') }}",
                    ]
                }
            ],
        },
    }
    assert {v for _, v in _fields(config).values()} == {
        "climate.room_0",
        "sensor.wall",
        "sensor.air",
        "binary_sensor.window",
        "switch.plug_0",
        "sensor.humidity_0",
        "input_number.limit",
        "input_datetime.end",
        "sensor.outdoor",
        "sensor.sunlight",
        "input_datetime.return",
        "input_select.mode",
        "switch.guest",
        "{{ is_state('binary_sensor.away', 'on') }}",
    }


@pytest.mark.asyncio
async def test_replace_rebinds_and_persists(climate_server):
    hass, entry, _ = climate_server
    manager = entry.runtime_data
    rooms = setup_rooms(hass)[:2]
    rooms[0]["temperature_sensor"] = "sensor.previous"
    hass.states.async_set("sensor.wrong", "42", {"device_class": "humidity"})
    await manager.replace(0, {**manager.config, "rooms": rooms})
    provider = hass.data[REGISTRY]["climate_manager"]
    fields = provider.snapshot()
    key = next(k for k, (_, v) in fields.items() if v == "switch.plug_0")
    assert "Bureau 0" in fields[key][0] and "Prise" in fields[key][0]
    with pytest.raises(ValueError):
        provider.prepare(1, {("rooms", 0, "climate"): "climate.room_1"})
    with pytest.raises(ValueError):
        provider.prepare(1, {("rooms", 0, "name"): "new"})
    with pytest.raises(ValueError, match="Incompatible sensor"):
        provider.prepare(1, {("rooms", 0, "temperature_sensor"): "sensor.wrong"})
    save = provider.prepare(1, {key: "switch.plug_2"})
    undo = await save()
    assert (
        "switch.plug_2" in manager.ctrl._watched
        and "switch.plug_0" not in manager.ctrl._watched
    )
    with pytest.raises(ValueError, match="stale"):
        await save()
    await undo()
    assert provider.snapshot() == fields
    await provider.prepare(provider.revision, {key: "switch.plug_2"})()
    assert await hass.config_entries.async_reload(entry.entry_id)
    current = hass.data[REGISTRY]["climate_manager"]
    assert current is not provider and current.snapshot()[key][1] == "switch.plug_2"
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert "climate_manager" not in hass.data[REGISTRY]
