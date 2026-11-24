"""Glucose forecast from the twin state: the last known glucose plus the effect of the
bolus insulin and carbs that will be absorbed between that reading and the target time.

    G(T) = G(t0) - ISF * [insulin absorbed in (t0, T]] + ISF / CR * [carbs absorbed in (t0, T]]

t0 is the time of the latest glucose known at the forecast time t, and T = t + horizon.
ISF (mg/dL per U) and CR (g per U) come from the pump's Bolus Wizard settings (the `isf` and
`carb_ratio` signals, Medtronic only). Only doses and meals known at t are used: nothing new
is assumed to happen after t. Basal and long-acting insulin are assumed to balance the
body's own glucose production, so they do not move the forecast.
"""
from dataclasses import dataclass

import pandas as pd


@dataclass
class Settings:
    """Insulin sensitivity and carb ratio by hour of day, a step function like a pump profile."""
    isf: list   # 24 values, mg/dL per U
    cr: list    # 24 values, g per U

    @classmethod
    def from_events(cls, events, until=None):
        """Median of the logged settings per hour of day, from events with timestamp < until.

        Hours with no setting take the value of the closest earlier hour that has one
        (wrapping around midnight), as a pump profile holds until its next step.
        """
        ev = events if until is None else events[events["timestamp"] < until]
        out = {}
        for sig in ("isf", "carb_ratio"):
            s = ev[ev["signal"] == sig]
            if s.empty:
                raise ValueError(f"no {sig} events: the patient has no Bolus Wizard settings")
            by_hour = s.groupby(s["timestamp"].dt.hour)["value"].median()
            hours = [by_hour.get(h) for h in range(24)]
            first = next(h for h in range(24) if hours[h] is not None)
            for i in range(first, first + 24):
                if hours[i % 24] is None:
                    hours[i % 24] = hours[(i - 1) % 24]
            out[sig] = [float(v) for v in hours]
        return cls(isf=out["isf"], cr=out["carb_ratio"])

    def at(self, ts):
        return self.isf[ts.hour], self.cr[ts.hour]


def predict(state, t0, g0, target, settings, at=None):
    """Forecast glucose at `target` from the reading (t0, g0) and the doses in `state`.

    `at` is the time the settings are looked up for (default: t0).
    """
    isf, cr = settings.at(at if at is not None else t0)
    insulin = state.bolus_absorbed(target) - state.bolus_absorbed(t0)
    carbs = state.carbs_absorbed(target) - state.carbs_absorbed(t0)
    return g0 - isf * insulin + isf / cr * carbs


def linear_trend(history, t0, target, window=pd.Timedelta(minutes=30)):
    """Extrapolate a least-squares line through the readings in (t0 - window, t0].

    `history` is a list of (timestamp, value) sorted by timestamp, ending at t0.
    Falls back to the last value with fewer than two readings.
    """
    pts = [(t, g) for t, g in history if t0 - window < t <= t0]
    if len(pts) < 2:
        return history[-1][1]
    xs = [(t - t0) / pd.Timedelta(minutes=1) for t, _ in pts]
    ys = [g for _, g in pts]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return ys[-1]
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
    return my + slope * ((target - t0) / pd.Timedelta(minutes=1) - mx)
