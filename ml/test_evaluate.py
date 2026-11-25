import pandas as pd
import pytest

from ml.evaluate import fit_tau_insulin
from twin.state import Params, PatientState

T0 = pd.Timestamp("2020-01-01 08:00")


def pump_log(true_tau, noise=None):
    """Boluses every 3 h and the pump's active insulin 1-2 h after each, using `true_tau`."""
    rows, state = [], PatientState(Params(tau_insulin=true_tau))
    for i in range(12):
        t = T0 + pd.Timedelta(hours=3 * i)
        state.update(t, "bolus", 2.0 + i % 3)
        rows.append((t, "bolus", 2.0 + i % 3))
        for k, m in enumerate((60, 100)):
            check = t + pd.Timedelta(minutes=m)
            value = state.insulin_on_board(check)["bolus"]
            rows.append((check, "active_insulin", noise(i, k) if noise else value))
    return pd.DataFrame(rows, columns=["timestamp", "signal", "value"]).assign(detail=None)


def test_recovers_the_pumps_tau():
    fit = fit_tau_insulin(pump_log(45))
    assert fit["used"] and fit["tau"] == 45 and fit["rmse"] == pytest.approx(0, abs=1e-9)


def test_only_uses_events_before_until():
    ev = pump_log(45)
    assert fit_tau_insulin(ev, until=T0 + pd.Timedelta(minutes=61))["n"] == 1


def test_falls_back_to_default_when_pump_does_not_match():
    fit = fit_tau_insulin(pump_log(45, noise=lambda i, k: float((i * 7 + k * 3) % 5)))
    assert not fit["used"] and fit["tau"] == Params().tau_insulin
