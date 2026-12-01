import numpy as np
import pandas as pd
import pytest

from twin.fit_tau import absorbed, delivery, nearest, on_board_at
from twin.state import Params, PatientState, on_board

T0 = pd.Timestamp("2020-01-01 08:00")


def at(minutes):
    return T0 + pd.Timedelta(minutes=minutes)


EVENTS = pd.DataFrame([
    (at(0), "basal_rate", 0.8, None),
    (at(30), "bolus", 4.0, "Normal"),
    (at(45), "carbs", 50.0, None),
    (at(90), "bolus", 3.0, "Square over 0 days 01:00:00"),
    (at(120), "basal_rate", 1.2, None),
    (at(200), "pump_suspend", np.nan, None),
    (at(260), "pump_resume", np.nan, None),
    (at(300), "long_insulin", 10.0, None),
], columns=["timestamp", "signal", "value", "detail"])


@pytest.mark.parametrize("tau", [35.0, 55.0, 90.0])
def test_matches_patient_state(tau):
    """The vectorised on-board amount equals the replayed PatientState at every time.

    Doses older than NEGLIGIBLE * tau are dropped (as PatientState.snapshot does), hence the tolerance.
    """
    _, doses, segs, meals = delivery(EVENTS, T0)
    t = np.arange(0, 600, 7.0)
    iob = on_board_at(t, t, doses, segs, tau)
    cob = on_board_at(t, t, meals, np.empty((0, 3)), tau)
    for k, m in enumerate(t):
        s = PatientState(Params(tau_insulin=tau, tau_carbs=tau))
        for ev in EVENTS[EVENTS["timestamp"] <= at(m)].itertuples(index=False):
            s.update(ev.timestamp, ev.signal, ev.value, ev.detail)
        assert iob[k] == pytest.approx(sum(s.insulin_on_board(at(m)).values()), abs=1e-3)
        assert cob[k] == pytest.approx(s.carbs_on_board(at(m)), abs=1e-3)


def test_absorbed_uses_only_the_past():
    """A dose given after the origin adds nothing to what is absorbed after it."""
    _, doses, segs, _ = delivery(EVENTS[EVENTS["signal"] == "bolus"], T0)
    t, gap = np.array([20.0, 30.0, 40.0]), np.array([60.0, 60.0, 60.0])
    a = absorbed(t, gap, doses, segs, 55.0)
    assert a[0] == 0.0          # first bolus at 30 is after the origin at 20
    assert a[1] == pytest.approx(4.0 * (1 - on_board(60, 55.0)))
    assert a[2] == pytest.approx(4.0 * (on_board(10, 55.0) - on_board(70, 55.0)))


def test_nearest_respects_tolerance():
    times = np.array([0.0, 15.0, 31.0, 60.0])
    assert list(nearest(times, np.array([14.0, 30.0, 45.0, 80.0]))) == [1, 2, -1, -1]
