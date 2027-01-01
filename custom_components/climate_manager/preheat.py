"""Plan a comfort deadline and measure the result of actual preheat orders."""

from dataclasses import asdict, dataclass
from statistics import median

from .thermal import (
    CONFIRMATION,
    HORIZON,
    MAX_GAP,
    MAX_RECORDS,
    MINUTE,
    adjusted_minutes,
)


@dataclass(slots=True)
class Attempt:
    due: float
    target: float
    minutes: float
    sent: float
    result: str = "running"
    arrival: float | None = None
    observed: float | None = None
    # Raw estimate at dispatch, before feedback and the user advance limit.
    baseline: float | None = None

    def valid(self):
        def number(n):
            return type(n) in (float, int) and 0 < n < 1e11

        if not (
            all(number(n) for n in (self.sent, self.due, self.target, self.minutes))
            and self.sent < self.due <= self.sent + HORIZON
            and self.minutes <= HORIZON / MINUTE
        ):
            return False
        if self.baseline is not None and not (
            number(self.baseline) and self.baseline <= HORIZON / MINUTE
        ):
            return False
        if self.observed is not None and not (
            number(self.observed)
            and self.sent <= self.observed <= self.sent + HORIZON + MAX_GAP
        ):
            return False
        if self.result == "reached":
            return (
                number(self.arrival)
                and self.sent <= self.arrival <= self.sent + HORIZON
            )
        return self.arrival is None and self.result in (
            "running",
            "missed",
            "interrupted",
        )


class Comfort:
    """One bounded log per physical room. Only a sent order can hold a target."""

    def __init__(self, rows=None):
        self.rows = []
        self.first = None
        if isinstance(rows, list):
            for row in rows[-MAX_RECORDS:]:
                try:
                    # Keep previous schedule attempts, never resume a removed lead.
                    data = dict(**row)
                    if data.pop("vacation", False) is not False:
                        continue
                    attempt = Attempt(**data)
                except TypeError:
                    continue
                if attempt.valid():
                    self.rows.append(attempt)

    def data(self):
        return [asdict(row) for row in self.rows]

    def correction(self, target):
        """Learn timing bias, not lateness imposed by a cap or a delayed dispatch."""
        residuals = [
            (r.arrival - r.sent) / MINUTE - r.baseline
            for r in self.rows
            if r.result == "reached" and r.baseline is not None and r.target == target
        ][-7:]
        if len(residuals) < 3:
            return 0
        # Ramp in over five comparable attempts. Never add the previous correction twice.
        weight = min(len(residuals) / 5, 1)
        return round(weight * max(-30, min(30, median(residuals))), 2)

    def plan(self, now, due, target, limit, predict):
        info = {"due": due, "target": target}
        old = self.rows[-1] if self.rows else None
        if (
            old
            and old.due == due
            and old.target == target
            and old.sent <= now
            and old.result in ("running", "reached")
        ):
            return dict(info, minutes=old.minutes, start=old.sent, state="active")
        minutes = predict()
        if minutes is None:
            return dict(info, state="unavailable")
        if minutes == 0:
            return dict(info, state="warm")
        baseline = minutes
        minutes = adjusted_minutes(baseline, self.correction(target))
        start = due - min(minutes * MINUTE, limit)
        return dict(
            info,
            minutes=minutes,
            baseline=baseline,
            start=start,
            state="ready" if start <= now else "planned",
        )

    def sent(self, plan, stamp):
        if plan["state"] != "ready":
            return
        self.interrupt()
        self.rows.append(
            Attempt(
                plan["due"],
                plan["target"],
                plan["minutes"],
                stamp,
                baseline=plan.get("baseline"),
            )
        )
        del self.rows[:-MAX_RECORDS]
        self.first = None

    def interrupt(self):
        if self.rows and self.rows[-1].result == "running":
            self.rows[-1].result = "interrupted"
            return True
        return False

    def observe(self, stamp, status, point):
        """Score comfort on the first crossing confirmed for five minutes."""
        if not self.rows or self.rows[-1].result != "running":
            return False
        row = self.rows[-1]
        # A reload can occur hours into a well-observed warm-up.
        last = row.observed or row.sent
        if stamp < last:
            return False
        plan = status.get("preheat") or {}
        if (
            status.get("target") != row.target
            or status.get("error")
            or status.get("manual")
            or status.get("source") == "forced"
            or status.get("contact")
            or not status.get("enabled")
            or (
                stamp < row.due
                and (status.get("source") != "preheat" or plan.get("due") != row.due)
            )
            or stamp - last > MAX_GAP
        ):
            return self.interrupt()
        if status.get("pending"):
            self.first = None
            return False
        if point is None or point.target != row.target:
            return self.interrupt()
        row.observed = stamp
        if point.air < row.target:
            self.first = None
        elif self.first is None and row.sent <= point.observed <= row.sent + HORIZON:
            self.first = point.observed
        if self.first is not None:
            if point.observed - self.first < CONFIRMATION:
                return False
            row.arrival = self.first
            row.result = "reached"
            return True
        if stamp >= row.sent + HORIZON:
            row.result = "missed"
            return True
        return False

    def summary(self):
        errors = [abs(r.arrival - r.due) for r in self.rows if r.result == "reached"]
        total = len(errors) + sum(r.result == "missed" for r in self.rows)
        return {
            "recent": [asdict(row) for row in reversed(self.rows[-6:])],
            "total": total,
            "error": round(median(errors) / MINUTE, 1) if errors else None,
            "on_time": round(100 * sum(e <= 10 * MINUTE for e in errors) / total)
            if total
            else None,
        }
