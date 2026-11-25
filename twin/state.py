"""Patient state for the digital twin: insulin and carbs still on board.

Every dose is absorbed through two equal compartments in series (Hovorka et al., 2004), so
the fraction still on board t minutes after a dose is

    on_board(t) = (1 + t/tau) * exp(-t/tau)

Continuous delivery (basal, square/dual boluses, long-acting insulin) is a stream of tiny
doses; its insulin on board is integrated in closed form, so nothing is resampled.

Feed events in replay order with `update(...)`, then call `snapshot(now)` at any time.
"""
import math
import re
from dataclasses import dataclass

import pandas as pd

ONE_MIN = pd.Timedelta(minutes=1)
NEGLIGIBLE = 15  # multiples of tau after which a dose is dropped (on_board < 1e-5)


@dataclass
class Params:
    tau_insulin: float = 55.0        # min; peak of rapid-acting absorption (Hovorka: 55)
    tau_carbs: float = 40.0          # min; peak of carb absorption (Hovorka: 40)
    long_insulin_hours: float = 24.0  # long-acting insulin modelled as flat delivery


def on_board(t, tau):
    """Fraction of a dose given t minutes ago that is not yet absorbed."""
    if t <= 0:
        return 1.0 if t == 0 else 0.0
    x = t / tau
    return (1 + x) * math.exp(-x)


def on_board_integral(u, tau):
    """Integral of on_board over [0, u] minutes."""
    if u <= 0:
        return 0.0
    x = u / tau
    return tau * (2 - (2 + x) * math.exp(-x))


def minutes(delta):
    return delta / ONE_MIN


class PatientState:
    def __init__(self, params=None):
        self.p = params or Params()
        self.doses = []     # (time, units, kind) given at once
        self.meals = []     # (time, grams)
        self.segments = []  # [start, end or None, units/min, kind] delivered continuously
        self.basal_rate = None   # last logged rate, U/h (pumps log the delivered rate)
        self.suspended = False
        self.temp_basal = None   # informational: % of the active temp basal, if any
        self.last = {}           # signal -> (timestamp, value), newest by timestamp

    def update(self, timestamp, signal, value, detail=None):
        if signal == "bolus":
            duration = _duration(detail)
            if duration is not None and duration > pd.Timedelta(0):
                self._infuse(timestamp, duration, value, "bolus")
            else:
                self.doses.append((timestamp, value, "bolus"))
        elif signal == "long_insulin":
            self._infuse(timestamp, pd.Timedelta(hours=self.p.long_insulin_hours), value, "long")
        elif signal == "carbs":
            self.meals.append((timestamp, value))
        elif signal == "basal_rate":
            self.basal_rate = value
            self._restart_basal(timestamp)
        elif signal == "pump_suspend":
            self.suspended = True
            self._restart_basal(timestamp)
        elif signal == "pump_resume":
            self.suspended = False
            self._restart_basal(timestamp)
        elif signal == "temp_basal":
            self.temp_basal = None if value == 100 else value

        prev = self.last.get(signal)
        if prev is None or timestamp >= prev[0]:
            self.last[signal] = (timestamp, value)

    def _infuse(self, start, duration, units, kind):
        self.segments.append([start, start + duration, units / minutes(duration), kind])

    def _restart_basal(self, t):
        for seg in self.segments:
            if seg[3] == "basal" and seg[1] is None:
                seg[1] = t
        rate = 0.0 if self.suspended or self.basal_rate is None else self.basal_rate
        if rate > 0:
            self.segments.append([t, None, rate / 60, "basal"])

    def _prune(self, now):
        horizon = pd.Timedelta(minutes=NEGLIGIBLE * max(self.p.tau_insulin, self.p.tau_carbs))
        self.doses = [d for d in self.doses if now - d[0] < horizon]
        self.meals = [m for m in self.meals if now - m[0] < horizon]
        self.segments = [s for s in self.segments if s[1] is None or now - s[1] < horizon]

    def insulin_on_board(self, now):
        """Units not yet absorbed, split by origin."""
        tau = self.p.tau_insulin
        iob = {"bolus": 0.0, "basal": 0.0, "long": 0.0}
        for t, units, kind in self.doses:
            iob[kind] += units * on_board(minutes(now - t), tau)
        for start, end, rate, kind in self.segments:
            if now <= start:
                continue
            delivered_until = now if end is None or end > now else end
            iob[kind] += rate * (on_board_integral(minutes(now - start), tau)
                                 - on_board_integral(minutes(now - delivered_until), tau))
        return iob

    def carbs_on_board(self, now):
        return sum(g * on_board(minutes(now - t), self.p.tau_carbs) for t, g in self.meals)

    def bolus_absorbed(self, at):
        """Bolus units (known so far) delivered by `at` and already absorbed by then.

        `at` may lie before or after the latest event. Only the difference between two
        times is meaningful, since doses older than the pruning horizon are dropped.
        """
        delivered = sum(u for t, u, kind in self.doses if kind == "bolus" and t <= at)
        for start, end, rate, kind in self.segments:
            if kind == "bolus" and at > start:
                delivered += rate * minutes((at if end is None or end > at else end) - start)
        return delivered - self.insulin_on_board(at)["bolus"]

    def carbs_absorbed(self, at):
        """Grams of carbs (known so far) eaten by `at` and already absorbed by then."""
        eaten = sum(g for t, g in self.meals if t <= at)
        return eaten - self.carbs_on_board(at)

    def snapshot(self, now):
        self._prune(now)
        iob = self.insulin_on_board(now)
        glucose = max((self.last[s] for s in ("glucose", "glucose_scan") if s in self.last),
                      default=(None, None))
        return {
            "time": now,
            "glucose": glucose[1],
            "glucose_age_min": minutes(now - glucose[0]) if glucose[0] is not None else None,
            "iob": sum(iob.values()),
            "iob_bolus": iob["bolus"],
            "iob_basal": iob["basal"],
            "iob_long": iob["long"],
            "cob": self.carbs_on_board(now),
            "basal_rate": 0.0 if self.suspended else self.basal_rate,
            "suspended": self.suspended,
            "temp_basal": self.temp_basal,
        }


def _duration(detail):
    m = re.search(r"over (.+)$", detail) if isinstance(detail, str) else None
    return pd.to_timedelta(m.group(1)) if m else None
