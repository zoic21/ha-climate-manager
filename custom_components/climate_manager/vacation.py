"""One return deadline per trip, with an independent warm-up for each room."""

from typing import NamedTuple

from .conditions import MISSING, UNAVAILABLE, require
from .thermal import HOUR

GRACE = 4 * HOUR


class Trip(NamedTuple):
    due: float
    phase: str

    @classmethod
    def restore(cls, row):
        require(
            isinstance(row, list)
            and len(row) == 2
            and type(row[0]) in (int, float)
            and 0 < row[0] < 1e11
            and row[1] in ("away", "return", "done"),
            "État des vacances invalide",
        )
        return cls(*row)


def return_time(state):
    if not state or state.state in MISSING:
        return None
    attrs = state.attributes
    due = attrs.get("timestamp")
    if (
        attrs.get("has_date")
        and attrs.get("has_time")
        and type(due) in (int, float)
        and 0 < due < 1e11
    ):
        return due
    return None


def current_trip(previous, due, stamp, checks, get_state, slot):
    """Only a trip actually observed before arrival can mask rules afterwards."""
    trip = previous if previous and previous.due == due else None
    if trip and (trip.phase == "done" or stamp >= due + GRACE):
        return Trip(due, "done")
    if not trip and stamp >= due:
        return None
    for _, check in checks:
        if not check.matches(get_state, slot):
            if check.outcome == UNAVAILABLE:
                return trip
            return Trip(due, "done") if trip else None
    if stamp >= due:
        return Trip(due, "return")
    return trip or Trip(due, "away")
