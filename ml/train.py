"""Fit the live forecast model for every patient and save it to ml/models/<patient>.json.

    python3 -m ml.train [--train-frac 0.7]

The model is age-aware shrinkage (see ml/baselines.py): the latest known glucose is pulled toward
the patient's mean glucose as it ages,

    forecast(t + h) = mean + (last - mean) * exp(-(age + h) / tau)

where `age` is how old the latest known reading is at forecast time t. `mean` and `tau` are fitted
on each patient's training period only: the first --train-frac of the span of their Libre historic
glucose, the same split as ml/evaluate.py. At each training target the latest reading is the one a
live system knew then (available_at <= forecast time), so the fit sees the same staleness as live use.

Needs only glucose, so it works for every patient with Libre historic readings (also Roche and pen
patients). The JSON also records the training error per horizon, which the live twin can compare
with its running error to detect drift. Retrain by running this again, then restart the twin.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from ml.baselines import fit_shrink_tau, shrink

ROOT = Path(__file__).resolve().parents[1]
HORIZONS = (30, 60)
MIN_READINGS = 200      # about two days of 15-minute readings in the training period
MODEL_NAME = "shrink-v1"


def read_glucose(path, chunksize=500_000):
    """Only the glucose rows of an event table (the big Fitbit signals are skipped)."""
    parts = []
    for chunk in pd.read_csv(path, usecols=["timestamp", "available_at", "signal", "value"],
                             parse_dates=["timestamp", "available_at"], chunksize=chunksize):
        parts.append(chunk[chunk["signal"].isin(["glucose", "glucose_scan"]) & chunk["value"].notna()])
    return pd.concat(parts, ignore_index=True)


def training_rows(readings, targets, horizons=HORIZONS):
    """For each training target and horizon: the latest reading known at the forecast time.

    The forecast time is target time - horizon. The latest known reading is the one with the
    newest timestamp among those with available_at <= forecast time (a batch of old readings that
    arrives later does not count). Targets with nothing known yet are dropped.
    """
    r = readings.dropna(subset=["available_at"]).sort_values("available_at", kind="stable")
    ts, av, val = r["timestamp"].to_numpy(), r["available_at"].to_numpy(), r["value"].to_numpy()
    frames = []
    for h in horizons:
        q = pd.DataFrame({"target_time": targets["timestamp"].to_numpy(),
                          "target": targets["value"].to_numpy()})
        q["origin"] = q["target_time"] - pd.Timedelta(minutes=h)
        q = q.sort_values("origin", kind="stable").reset_index(drop=True)
        origins = q["origin"].to_numpy()
        last_t = np.full(len(q), np.datetime64("NaT"), dtype="datetime64[ns]")
        last_g = np.full(len(q), np.nan)
        i, best_t, best_g = 0, None, np.nan
        for k, o in enumerate(origins):
            while i < len(av) and av[i] <= o:
                if best_t is None or ts[i] >= best_t:
                    best_t, best_g = ts[i], val[i]
                i += 1
            if best_t is not None:
                last_t[k], last_g[k] = best_t, best_g
        q["last"] = last_g
        q["glucose_age_min"] = (origins - last_t) / np.timedelta64(1, "m")
        q["horizon"] = h
        frames.append(q.dropna(subset=["last"]))
    return pd.concat(frames, ignore_index=True)


def train_patient(readings, train_frac=0.7, horizons=HORIZONS):
    """Return the model dict for one patient, or None if there is too little training data."""
    hist = readings[readings["signal"] == "glucose"]
    if hist.empty:
        return None
    start, end = hist["timestamp"].min(), hist["timestamp"].max()
    split = start + train_frac * (end - start)
    train = hist[hist["timestamp"] < split]
    if len(train) < MIN_READINGS:
        return None
    mean = float(train["value"].mean())
    rows = training_rows(readings, train, horizons)
    if rows.empty:
        return None
    tau = fit_shrink_tau(rows, mean)
    if not np.isfinite(tau):
        return None
    err = (shrink(rows["last"], rows["glucose_age_min"], rows["horizon"], mean, tau)
           - rows["target"].to_numpy())
    train_mae = {str(h): float(np.abs(err[(rows["horizon"] == h).to_numpy()]).mean()) for h in horizons}
    return {"model": MODEL_NAME, "mean": mean, "tau": float(tau), "horizons": list(horizons),
            "trained_until": split.isoformat(), "train_frac": train_frac,
            "n_train_readings": int(len(train)), "train_mae": train_mae}


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("patients", nargs="*", help="patient IDs (default: every event table)")
    ap.add_argument("--events-dir", default=ROOT / "data" / "processed" / "events", type=Path)
    ap.add_argument("--models-dir", default=ROOT / "ml" / "models", type=Path)
    ap.add_argument("--train-frac", type=float, default=0.7)
    a = ap.parse_args()

    paths = ([a.events_dir / f"{p}.csv" for p in a.patients] if a.patients
             else sorted(a.events_dir.glob("HUPA*P.csv")))
    if not paths:
        raise SystemExit(f"No event tables in {a.events_dir}. Run python3 notebooks/loader.py first.")
    a.models_dir.mkdir(parents=True, exist_ok=True)
    for path in paths:
        patient = path.stem
        model = train_patient(read_glucose(path), a.train_frac)
        if model is None:
            print(f"{patient}: skipped (too little historic glucose)", flush=True)
            continue
        (a.models_dir / f"{patient}.json").write_text(json.dumps({"patient": patient, **model}, indent=2))
        mae = ", ".join(f"+{h} min {v:.1f}" for h, v in model["train_mae"].items())
        print(f"{patient}: mean {model['mean']:.0f} mg/dL, tau {model['tau']:.0f} min, "
              f"trained until {model['trained_until'][:16]}, training MAE {mae}", flush=True)
    print(f"\nSaved to {a.models_dir}. Replay each patient from its 'trained until' time, e.g.\n"
          f"  docker compose run --rm replayer <patient> --speed 3600 --start <trained until>")


if __name__ == "__main__":
    main()