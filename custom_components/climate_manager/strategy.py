"""Translate a zone's selected settings into a decision and a device command."""

from dataclasses import dataclass
from math import isclose
from typing import NotRequired, TypedDict

from .conditions import MISSING, number


class Command(TypedDict):
    """JSON shape shared by HA service calls, reported state and the order journal."""

    hvac_mode: str
    temperature: NotRequired[float]


def aligned(delta, step):
    """Match the thermostat's grid relative to its minimum temperature."""
    if step <= 0:
        return False
    index = delta / step
    return isclose(index, round(index), rel_tol=0, abs_tol=1e-6)


def setpoint(command: Command | None):
    if command is None:
        return None
    return "off" if command["hvac_mode"] == "off" else command["temperature"]


@dataclass(frozen=True, slots=True)
class Decision:
    """One selected target, before and after any thermal adjustment."""

    source: str
    profile: str | None = None
    base_target: float | None = None
    command: Command | None = None
    rule: str | None = None
    correction_reason: str | None = None

    def publish(self, status):
        target = setpoint(self.command)
        status.update(
            source=self.source,
            profile=self.profile,
            rule=self.rule,
            base_target=self.base_target,
            correction=target - self.base_target
            if self.base_target is not None
            else None,
            correction_reason=self.correction_reason,
            target=target,
            # A contact check holds the order without erasing the target.
            command=None if status.get("error") else self.command,
        )


def profile_style(profile):
    return {key: profile[key] for key in ("icon", "color") if key in profile}


def resolve(profiles, key):
    """Resolve a profile or fixed setpoint. Empty slots have neither."""
    if key is None:
        return None, None
    if isinstance(key, str):
        return key, profiles[key]["temperature"]
    return "fixed", key


class Heating:
    """The valve regulates the room. The strategy selects a single heat setpoint."""

    mode = "heat"
    minimum = 10
    maximum = 25
    step = 0.5

    def valid_temperature(self, value):
        return (
            type(value) in (float, int)
            and self.minimum <= value <= self.maximum
            and value % self.step == 0
        )

    def valid_profile(self, profile):
        if not isinstance(profile, dict) or profile.keys() - {"icon", "color"} != {
            "name",
            "temperature",
            "tolerance",
        }:
            return False
        base, margin = profile["temperature"], profile["tolerance"]
        return (
            self.valid_temperature(base)
            and type(margin) in (int, float)
            and 0 <= margin <= min(base - self.minimum, self.maximum - base)
            and margin % self.step == 0
        )

    def decide(self, profiles, source, profile, target, rule, forced, name=None):
        if forced is not None:
            source, name = "forced", None
            profile, target = resolve(profiles, forced)
        elif rule is not None:
            override, value = resolve(
                profiles, rule.get("profil") or rule["temperature"]
            )
            if not rule.get("minimum") or target is None or value > target:
                profile, target = override, value
                source, name = "rule", rule["nom"]
        if target is None:
            return Decision("gap")
        return Decision(source, profile, target, self.command(target), rule=name)

    def is_resume(self, settings):
        """A 5 °C heating request releases a manual hold once confirmed."""
        return (
            settings is not None
            and settings.get("hvac_mode", self.mode) == self.mode
            and settings.get("temperature") == 5
        )

    def command(self, temperature):
        return Command(hvac_mode=self.mode, temperature=temperature)

    @staticmethod
    def _valid_reading(value):
        # The valve's range can exceed that of profiles. Never journal a
        # reading that could not be loaded again on the next HA start.
        return type(value) in (int, float) and -100 <= value <= 200

    def reported_temperature(self, state):
        try:
            value = number(state.attributes.get("temperature"))
        except ValueError:
            return None
        return value if self._valid_reading(value) else None

    def reported(self, state):
        if state is None or state.state in MISSING:
            return None
        if state.state == "off":
            return Command(hvac_mode="off")
        if (value := self.reported_temperature(state)) is None:
            return None
        return Command(hvac_mode=state.state, temperature=value)

    def valid_command(self, command):
        if not isinstance(command, dict):
            return False
        if command == {"hvac_mode": "off"}:
            return True
        return (
            command.keys() == {"hvac_mode", "temperature"}
            and command["hvac_mode"] == self.mode
            and self._valid_reading(command["temperature"])
        )


STRATEGIES = {"heating": Heating()}
