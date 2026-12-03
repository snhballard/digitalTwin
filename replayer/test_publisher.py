import json

import pandas as pd
import pytest

from replayer.publisher import Pause, make_message, select, stream


def events():
    return pd.DataFrame({
        "timestamp": pd.to_datetime(["2018-07-12 13:00:00", "2018-07-12 13:00:00",
                                     "2018-07-12 13:01:00", "2018-07-12 13:02:00"]),
        "available_at": pd.to_datetime(["2018-07-12 13:00:00", "2018-07-12 13:10:00",
                                        "2018-07-12 13:01:00", None]),
        "signal": ["bolus", "glucose", "pump_suspend", "glucose"],
        "value": [3.3, 143.0, float("nan"), 120.0],
        "unit": ["U", "mg/dL", pd.NA, "mg/dL"],
        "source": ["roche", "libre", "roche", "libre"],
        "detail": ["Square over 0 days 01:00:00", pd.NA, "Parada", pd.NA],
    })


def test_message_follows_the_contract():
    ev = events()
    topic, payload = make_message("HUPA0004P", 7, next(ev.itertuples(index=False)))
    assert topic == "hupa/HUPA0004P/bolus"
    assert json.loads(payload) == {
        "patient": "HUPA0004P", "signal": "bolus", "seq": 7,
        "timestamp": "2018-07-12T13:00:00", "available_at": "2018-07-12T13:00:00",
        "value": 3.3, "unit": "U", "source": "roche", "detail": "Square over 0 days 01:00:00"}


def test_missing_values_become_null():
    ev = events()
    rows = list(ev.itertuples(index=False))
    msg = json.loads(make_message("P", 1, rows[2])[1])
    assert msg["value"] is None and msg["unit"] is None
    msg = json.loads(make_message("P", 1, rows[3])[1])      # no available_at (by=timestamp use)
    assert msg["available_at"] is None


def test_select_skips_unavailable_and_orders_by_arrival():
    ev, skipped = select(events(), "available_at")
    assert skipped == 1
    assert list(ev["signal"]) == ["bolus", "pump_suspend", "glucose"]  # glucose arrives last
    ev, skipped = select(events(), "available_at", start=pd.Timestamp("2018-07-12 13:00:30"))
    assert list(ev["signal"]) == ["pump_suspend", "glucose"]


def test_stream_keeps_the_schedule_without_drift():
    ev, _ = select(events(), "available_at")
    now = [100.0]
    slept, sent = [], []

    def clock():
        return now[0]

    def sleep(d):
        slept.append(d)
        now[0] += d + 0.001            # every sleep overshoots by 1 ms

    count, _, late = stream(ev, "P", lambda t, p: sent.append(t), speed=60, clock=clock, sleep=sleep)
    assert count == 3 and len(sent) == 3
    # due offsets (s) with speed 60: 0, 1 (60 s), 10 (600 s). Overshoot must not accumulate.
    assert late[-1] == pytest.approx(0.001, abs=1e-6)
    assert now[0] - 100.0 == pytest.approx(10.0, abs=0.01)   # the run took 10 s in total

def test_pause_shifts_the_schedule():
    """Time spent paused is added to every later due time: nothing is published while paused,
    and the replay does not rush to catch up afterwards."""
    ev, _ = select(events(), "available_at")
    now, sent = [100.0], []
    pause = Pause(clock=lambda: now[0])

    def sleep(d):
        now[0] += d

    def publish(topic, payload):
        sent.append((topic, now[0]))
        if len(sent) == 1:           # pause for 30 s right after the first message
            pause.set(True)
            now[0] += 30
            pause.set(False)

    _, _, late = stream(ev, "P", publish, speed=60, clock=lambda: now[0], sleep=sleep, pause=pause)
    # due offsets (s) with speed 60: 0, 1, 10, each later one shifted by the 30 s pause
    assert [t for _, t in sent] == pytest.approx([100.0, 131.0, 140.0])
    assert max(late) == pytest.approx(0.0, abs=1e-9)
    assert pause.total == pytest.approx(30.0)


def test_pause_set_reports_changes_only():
    pause = Pause(clock=lambda: 0.0)
    assert pause.set(True) and not pause.set(True)
    assert pause.set(False) and not pause.set(False)


def test_stop_ends_the_replay_early():
    ev, _ = select(events(), "available_at")
    now, sent = [100.0], []
    pause = Pause(clock=lambda: now[0])

    def publish(topic, payload):
        sent.append(topic)
        pause.stop()                 # stop right after the first message

    count, _, _ = stream(ev, "P", publish, speed=60, clock=lambda: now[0],
                         sleep=lambda d: now.__setitem__(0, now[0] + d), pause=pause)
    assert count == 1 and len(sent) == 1


def test_stop_while_paused_ends_the_pause():
    now = [0.0]
    pause = Pause(clock=lambda: now[0])
    pause.set(True)
    now[0] = 12.0
    assert pause.stop() and not pause.stop()
    pause.wait()                     # returns at once instead of blocking
    assert not pause.paused and pause.total == pytest.approx(12.0)
    assert not pause.set(False)      # nothing left to resume
