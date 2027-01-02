"""Room decisions and house totals."""

from datetime import datetime

from homeassistant.components.sensor import (
    DOMAIN,
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.const import UnitOfTemperature

from .entity import ManagerEntity, MeasurementEntity, setup_entities
from .measurements import probes

TOTALS = {
    "active": "Pièces pilotées",
    "manual": "Pièces en manuel",
    "fault": "Pièces en erreur",
}
FIELDS = {
    "target": "Consigne calculée",
    "profile": "Profil actif",
    "source": "Origine de la consigne",
    "plan": "Planning actif",
    "next_target": "Prochaine consigne",
    "next": "Prochain changement",
}


async def async_setup_entry(hass, entry, async_add_entities):
    setup_entities(hass, entry, async_add_entities, DOMAIN, sensors)


def sensors(entry, room):
    if room and probes(room):
        yield AmbientTemperature(entry, room, "ambient", "Température ambiante")
    fields = FIELDS if room else TOTALS
    for field, name in fields.items():
        yield DecisionSensor(entry, room, field, name)


class AmbientTemperature(MeasurementEntity, SensorEntity):
    _attr_device_class = SensorDeviceClass.TEMPERATURE
    _attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 1

    def read(self, ctrl, status):
        temperature = self.manager.temperatures.get(self.key)
        value = temperature.reading.value if temperature else None
        self._attr_native_value = value
        self._attr_available = value is not None
        self._attr_extra_state_attributes = {"ambient_room": self.key}
        return value


class DecisionSensor(ManagerEntity, SensorEntity):
    def __init__(self, entry, room, field, name):
        super().__init__(entry, room, field, name)
        self._last_status = None
        if field in ("target", "next_target"):
            self._attr_device_class = SensorDeviceClass.TEMPERATURE
            self._attr_native_unit_of_measurement = UnitOfTemperature.CELSIUS
        elif field == "next":
            self._attr_device_class = SensorDeviceClass.TIMESTAMP
        else:
            self._attr_icon = "mdi:home-thermometer-outline"

    def read(self, ctrl, status):
        attrs = None
        if self.field == "active":
            value = sum(ctrl.enabled and not s["manual"] for s in ctrl.status.values())
        elif self.key is None:
            value = sum(bool(s[self.field]) for s in ctrl.status.values())
        else:
            value = status.get(self.field)
            if self.field == "next" and value:
                value = datetime.fromisoformat(value)
            elif self.field == "target" and value == "off":
                value = None
            elif self.field == "profile":
                attrs = {"profile_name": status.get("profile_name")}
            elif self.field == "source" and status:
                # A single Recorder stream keeps each decision and its explanation
                # together, even when only a rule or the reported setpoint changes.
                if status is self._last_status:
                    return self._last
                self._last_status = status
                attrs = {
                    k: status[k]
                    for k in (
                        "plan",
                        "rule",
                        "profile",
                        "profile_name",
                        "strategy",
                        "base_target",
                        "correction",
                        "correction_reason",
                        "command",
                        "target",
                        "actual",
                        "manual",
                        "pending",
                        "contact",
                        "error",
                        "error_code",
                        "fault",
                    )
                }
                if "tolerance" in status:
                    attrs["tolerance"] = status["tolerance"]
                if "profile_style" in status:
                    attrs["profile_style"] = status["profile_style"]
                if "wait_reason" in status:
                    attrs["wait_reason"] = status["wait_reason"]
                if status.get("preheat") and status["source"] == "preheat":
                    attrs["preheat"] = status["preheat"]
                elif status["source"] == "prestop":
                    attrs["next"] = status["next"]
                attrs["room_id"] = self.key
                attrs["analysis"] = ctrl.analysis[self.key]
            elif self.field == "next_target":
                attrs = {
                    k: status.get(k) for k in ("next_profile", "next_profile_name")
                }
        self._attr_native_value = value
        self._attr_extra_state_attributes = attrs
        return value, attrs
