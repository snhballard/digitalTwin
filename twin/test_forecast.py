import pandas as pd
import pytest

from twin.forecast import Settings, linear_trend, predict
from twin.state import PatientState, on_board

T0 = pd.Timestamp("2020-01-01 08:00")
FLAT = Settings(isf=[50.0] * 24, cr=[10.0] * 24)


def at(minutes):
    return T0 + pd.Timedelta(minutes=minutes)


def test_absorbed_is_delivered_minus_on_board():
    s = PatientState()
    s.update(T0, "bolus", 4.0)
    s.update(at(30), "carbs", 50.0)
    assert s.bolus_absorbed(at(-10)) == 0.0
    assert s.bolus_absorbed(at(55)) == pytest.approx(4 * (1 - on_board(55, 55)))
    assert s.carbs_absorbed(at(10)) == 0.0  # meal not eaten yet at that time
    assert s.carbs_absorbed(at(70)) == pytest.approx(50 * (1 - on_board(40, 40)))


def test_square_bolus_absorbs_fully_after_delivery():
    s = PatientState()
    s.update(T0, "bolus", 3.0, "Square over 0 days 02:00:00")
    assert s.bolus_absorbed(at(60)) < 1.5
    assert s.bolus_absorbed(at(24 * 60)) == pytest.approx(3.0, rel=1e-6)


def test_bolus_lowers_and_carbs_raise_the_forecast():
    s = PatientState()
    s.update(T0, "bolus", 2.0)
    assert predict(s, T0, 150.0, at(60), FLAT) < 150.0
    # A full absorption of 2 U lowers glucose by ISF * 2 = 100 mg/dL
    assert predict(s, T0, 150.0, at(24 * 60), FLAT) == pytest.approx(50.0, rel=1e-6)
    s.update(T0, "carbs", 20.0)  # 20 g at CR 10 g/U cancels 2 U
    assert predict(s, T0, 150.0, at(24 * 60), FLAT) == pytest.approx(150.0, rel=1e-6)


def test_only_absorption_after_the_reading_counts():
    s = PatientState()
    s.update(T0, "bolus", 2.0)
    late = predict(s, at(120), 150.0, at(180), FLAT)
    expected = 150.0 - 50 * 2 * (on_board(120, 55) - on_board(180, 55))
    assert late == pytest.approx(expected)


def test_settings_profile_by_hour():
    ev = pd.DataFrame({
        "timestamp": pd.to_datetime(["2020-01-01 07:10", "2020-01-02 07:50", "2020-01-01 13:00",
                                     "2020-01-01 07:30", "2020-01-01 20:00"]),
        "signal": ["isf", "isf", "isf", "carb_ratio", "carb_ratio"],
        "value": [40.0, 60.0, 80.0, 10.0, 12.0],
    })
    st = Settings.from_events(ev)
    assert st.at(at(0)) == (50.0, 10.0)                  # 08:00 holds the 07:00 step
    assert st.isf[13] == 80.0 and st.isf[3] == 80.0      # wraps past midnight
    assert st.cr[21] == 12.0
    assert Settings.from_events(ev, until=pd.Timestamp("2020-01-02")).isf[7] == 40.0
    with pytest.raises(ValueError):
        Settings.from_events(ev[ev["signal"] == "isf"])


def test_linear_trend():
    hist = [(at(-20), 100.0), (at(-10), 110.0), (at(0), 120.0)]
    assert linear_trend(hist, at(0), at(30)) == pytest.approx(150.0)
    assert linear_trend(hist[-1:], at(0), at(30)) == 120.0
