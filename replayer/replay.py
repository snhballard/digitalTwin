"""Replay a patient's event table (from notebooks/loader.py) as if it were arriving live.

    python -m replayer.replay HUPA0001P [--speed 3600] [--by available_at] [--every glucose]

Events are released in order of `available_at` (when a live system would have received
them); historic Libre glucose that never reached a live system is skipped. With --speed,
the replay waits in real time, scaled (3600 = one hour per second). Each event updates a
twin.state.PatientState; a state line is printed whenever an `--every` event arrives.
"""
import argparse
import time
from pathlib import Path

import pandas as pd

from twin.state import Params, PatientState

ROOT = Path(__file__).resolve().parents[1]
STATE_SIGNALS = {"glucose", "glucose_scan", "bolus", "long_insulin", "carbs", "basal_rate",
                 "pump_suspend", "pump_resume", "temp_basal"}


def read_events(path, signals=None):
    ev = pd.read_csv(path, parse_dates=["timestamp", "available_at"],
                     dtype={"signal": "string", "unit": "string", "source": "string",
                            "detail": "string"})
    return ev[ev["signal"].isin(signals)] if signals else ev


def replay(events, by="available_at", speed=None):
    """Yield (clock, event) in arrival order; sleeps between events when speed is set."""
    ev = events.dropna(subset=[by]).sort_values([by, "timestamp"], kind="stable")
    wall0 = clock0 = None
    for row in ev.itertuples(index=False):
        clock = getattr(row, by)
        if speed:
            if wall0 is None:
                wall0, clock0 = time.monotonic(), clock
            delay = (clock - clock0).total_seconds() / speed - (time.monotonic() - wall0)
            if delay > 0:
                time.sleep(delay)
        yield clock, row


def run(events, params=None, by="available_at", speed=None, every="glucose"):
    """Replay events through a fresh state; yield a snapshot at each `every` event."""
    state = PatientState(params)
    for clock, ev in replay(events, by=by, speed=speed):
        detail = ev.detail if isinstance(ev.detail, str) else None
        state.update(ev.timestamp, ev.signal, ev.value, detail)
        if ev.signal == every:
            yield state.snapshot(clock)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("patient", help="patient ID (e.g. HUPA0001P) or path to an event CSV")
    ap.add_argument("--events-dir", default=ROOT / "data" / "processed" / "events", type=Path)
    ap.add_argument("--by", default="available_at", choices=["available_at", "timestamp"])
    ap.add_argument("--speed", type=float, help="time scale, e.g. 3600 = 1 h per second")
    ap.add_argument("--every", default="glucose", help="print state when this signal arrives")
    ap.add_argument("--limit", type=int, help="stop after this many printed lines")
    a = ap.parse_args()

    path = Path(a.patient) if a.patient.endswith(".csv") else a.events_dir / f"{a.patient}.csv"
    events = read_events(path, STATE_SIGNALS | {a.every})
    skipped = int(events[a.by].isna().sum())
    if skipped:
        print(f"# {skipped} events never reached a live system and are skipped")
    print("time,glucose,glucose_age_min,iob,iob_bolus,iob_basal,iob_long,cob,basal_rate,suspended")
    for n, s in enumerate(run(events, by=a.by, speed=a.speed, every=a.every), 1):
        age = f"{s['glucose_age_min']:.0f}" if s["glucose_age_min"] is not None else ""
        basal = f"{s['basal_rate']:.2f}" if s["basal_rate"] is not None else ""
        print(f"{s['time']},{s['glucose'] if s['glucose'] is not None else ''},{age},"
              f"{s['iob']:.2f},{s['iob_bolus']:.2f},{s['iob_basal']:.2f},{s['iob_long']:.2f},"
              f"{s['cob']:.1f},{basal},{s['suspended']}", flush=True)
        if a.limit and n >= a.limit:
            break


if __name__ == "__main__":
    main()
