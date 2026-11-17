import math

import pandas as pd
import pytest

from twin.state import PatientState, on_board, on_board_integral

T0 = pd.Timestamp("2020-01-01 08:00")


def at(minutes):
    return T0 + pd.Timedelta(minutes=minutes)


def test_on_board_shape():
    assert on_board(0, 55) == 1.0
    assert on_board(-5, 55) == 0.0
    assert on_board(55, 55) == pytest.approx(2 / math.e)
    assert on_board(300, 55) < 0.03


def test_integral_matches_numeric():
    tau, u, n = 55.0, 200.0, 20000
    numeric = sum(on_board((i + 0.5) * u / n, tau) for i in range(n)) * u / n
    assert on_board_integral(u, tau) == pytest.approx(numeric, rel=1e-6)


def test_bolus_decays():
    s = PatientState()
    s.update(T0, "bolus", 4.0)
    assert s.snapshot(T0)["iob_bolus"] == pytest.approx(4.0)
    assert s.snapshot(at(55))["iob_bolus"] == pytest.approx(4 * 2 / math.e)


def test_square_bolus_equals_sum_of_small_doses():
    square, small = PatientState(), PatientState()
    square.update(T0, "bolus", 3.0, "Square over 0 days 01:00:00")
    for i in range(600):
        small.update(T0 + pd.Timedelta(seconds=6 * i + 3), "bolus", 3.0 / 600)
    for m in (10, 60, 180):
        assert square.snapshot(at(m))["iob_bolus"] == pytest.approx(
            small.snapshot(at(m))["iob_bolus"], rel=1e-4)


def test_basal_reaches_steady_state_and_stops_when_suspended():
    s = PatientState()
    s.update(T0, "basal_rate", 1.2)
    # Steady state: rate (U/min) * integral of on_board over [0, inf) = rate * 2 * tau
    assert s.snapshot(at(24 * 60))["iob_basal"] == pytest.approx(1.2 / 60 * 2 * 55, rel=1e-3)
    s.update(at(24 * 60), "pump_suspend", float("nan"))
    s.update(at(24 * 60 + 30), "basal_rate", 1.2)  # logged while suspended: not delivered
    suspended = s.snapshot(at(25 * 60))["iob_basal"]
    assert suspended < 1.2 / 60 * 2 * 55 * 0.75
    s.update(at(25 * 60), "pump_resume", float("nan"))
    assert s.snapshot(at(48 * 60))["iob_basal"] == pytest.approx(1.2 / 60 * 2 * 55, rel=1e-3)


def test_carbs_and_latest_glucose():
    s = PatientState()
    s.update(T0, "carbs", 60.0)
    s.update(at(30), "glucose", 140.0)
    s.update(at(15), "glucose", 120.0)  # arrives late with an older timestamp
    snap = s.snapshot(at(40))
    assert snap["cob"] == pytest.approx(60 * on_board(40, 40))
    assert snap["glucose"] == 140.0 and snap["glucose_age_min"] == 10
