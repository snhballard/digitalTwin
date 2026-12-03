"""Fit the live forecast model for every patient and save it to ml/models/<patient>.json.

    python3 -m ml.train [--train-frac 0.7]

The model is age-aware shrinkage (see ml/baselines.py): the latest known glucose is pulled toward
the patient's mean glucose as it ages,

    forecast(t + h) = mean + (last - mean) * exp(-(age + h) / tau)

where `age` is how old the latest known reading is at forecast time t. `mean` and `tau` are fitted
on each patient's training period only: the first --train-frac of the span of their Libre historic
glucose, the same split as ml/evaluate.py. At each training target the latest reading is the one a
live system knew then (available_at <= forecast time), so the fit sees the same staleness as live use.

Alongside the forecast it stores how far it typically misses: quantiles of the training error
(target - forecast) per horizon and per age of the latest reading, since an old reading gives a
wider range. A low alert fires when the low end of that range is below 70 mg/dL. The level sets
how far into the tail that end sits: at level 0.1 the range runs from the 10th to the 90th
percentile of past errors (an 80% band), and the alert means "at least ~10% chance of a low".

The dashboard lets the user pick the level. For every level the JSON stores what it achieved on
the training period (lows caught, share of alerts that were real lows, share of forecasts
flagged), so each setting has a meaning. `default_level`, the slider's starting position and the
setting reported in ml/alerts.py, is shared by all patients: the highest level (fewest alerts)
whose training recall, averaged over patients with at least MIN_LOWS training lows, reaches
TARGET_RECALL at every horizon. A missed low is worse than a false alarm, hence a recall target
rather than F1. See ml/model.py and ml/alerts.py.

Needs only glucose, so it works for every patient with Libre historic readings (also Roche and pen
patients). The JSON also records the training error per horizon, which the live twin can compare
with its running error to detect drift. Retrain by running this again, then restart the twin.
"""
import argparse
import json
from pathlib import Path

import numpy as np
import pandas as pd

from ml.baselines import AGE_BINS, fit_shrink_tau, shrink
from ml.model import LOW, ShrinkModel

ROOT = Path(__file__).resolve().parents[1]
HORIZONS = (30, 60)
MIN_READINGS = 200      # about two days of 15-minute readings in the training period
MODEL_NAME = "shrink-v1"
LEVELS = (0.02, 0.05, 0.1, 0.15, 0.2, 0.25, 0.3, 0.4)   # lower-tail levels offered to the user
QUANTILES = sorted({*LEVELS, *(round(1 - q, 6) for q in LEVELS), 0.5})
AGE_EDGES = AGE_BINS[1:-1]              # minutes; bins [0, 30), [30, 60), ..., [240, inf)
MIN_BIN_ROWS = 30                       # fewer training errors in an age bin: use the whole horizon
TARGET_RECALL = 0.6                     # default level: catch at least 60% of training lows
MIN_LOWS = 10                           # patients with fewer training lows do not vote on it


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


def error_quantiles(rows, mean, tau, horizons=HORIZONS):
    """Quantiles of the training error (target - forecast) per horizon and age-of-reading bin.

    A bin with fewer than MIN_BIN_ROWS errors uses the whole horizon. Splitting further by the
    latest glucose level was tried and gave no better alerts: too few training lows per bin.
    """
    err = rows["target"].to_numpy() - shrink(rows["last"], rows["glucose_age_min"],
                                             rows["horizon"], mean, tau)
    age, hz = rows["glucose_age_min"].to_numpy(), rows["horizon"].to_numpy()
    edges = [0, *AGE_EDGES, np.inf]
    by_horizon = {}
    for h in horizons:
        in_h = hz == h
        overall = np.quantile(err[in_h], QUANTILES)
        bins = []
        for lo, hi in zip(edges[:-1], edges[1:]):
            m = in_h & (age >= lo) & (age < hi)
            q = np.quantile(err[m], QUANTILES) if m.sum() >= MIN_BIN_ROWS else overall
            bins.append({f"{level:g}": float(v) for level, v in zip(QUANTILES, q)})
        by_horizon[str(h)] = bins
    return {"age_edges": list(AGE_EDGES), "by_horizon": by_horizon}


def alert_scores(model, rows, level):
    """(true positives, alerts, lows) of the low alert at `level` on the given rows."""
    alert = np.array([model.low_alert(r.last, r.glucose_age_min, r.horizon, level)
                      for r in rows.itertuples(index=False)], dtype=bool)
    low = rows["target"].to_numpy() < LOW
    return int((alert & low).sum()), int(alert.sum()), int(low.sum())


def level_stats(model, rows, levels=LEVELS):
    """Per level and horizon, how the low alert did on the given rows."""
    out = {}
    for level in levels:
        out[f"{level:g}"] = {}
        for h in model.horizons:
            tp, alerts, lows = alert_scores(model, rows[rows["horizon"] == h], level)
            n = int((rows["horizon"] == h).sum())
            out[f"{level:g}"][str(h)] = {
                "lows": lows, "alerts": alerts, "caught": tp, "forecasts": n,
                "recall": tp / lows if lows else None,
                "precision": tp / alerts if alerts else None,
                "flagged": alerts / n if n else None}
    return out


def choose_default_level(models, levels=LEVELS, target=TARGET_RECALL, min_lows=MIN_LOWS):
    """Shared level: the highest one whose mean training recall reaches `target` at every horizon.

    `models` are model dicts with `level_stats`. Returns (level, {level: {horizon: mean recall}}).
    """
    mean_recall = {}
    for level in levels:
        key = f"{level:g}"
        per_h = {}
        for h in models[0]["horizons"]:
            r = [m["level_stats"][key][str(h)]["recall"] for m in models
                 if m["level_stats"][key][str(h)]["lows"] >= min_lows]
            per_h[str(h)] = float(np.mean(r)) if r else float("nan")
        mean_recall[key] = per_h
    ok = [lv for lv in levels if all(v >= target for v in mean_recall[f"{lv:g}"].values())]
    return (max(ok) if ok else min(levels)), mean_recall


def train_all(paths, train_frac=0.7, log=print):
    """Train every patient, then set the shared default level. Returns {patient: model dict}."""
    models = {}
    for path in paths:
        model = train_patient(read_glucose(path), train_frac)
        if model is None:
            log(f"{path.stem}: skipped (too little historic glucose)")
            continue
        models[path.stem] = {"patient": path.stem, **model}
    if not models:
        return models
    level, mean_recall = choose_default_level(list(models.values()))
    for m in models.values():
        m["default_level"] = level
        m["default_level_rule"] = (f"highest level with mean training recall >= {TARGET_RECALL:g} "
                                   f"over patients with >= {MIN_LOWS} training lows")
    log(f"Default level {level:g}. Mean training recall per level and horizon: "
        + "; ".join(f"{k}: " + ", ".join(f"+{h} {v:.2f}" for h, v in r.items())
                    for k, r in mean_recall.items()))
    return models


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
    out = {"model": MODEL_NAME, "mean": mean, "tau": float(tau), "horizons": list(horizons),
           "trained_until": split.isoformat(), "train_frac": train_frac,
           "n_train_readings": int(len(train)), "train_mae": train_mae,
           "error_quantiles": error_quantiles(rows, mean, tau, horizons)}
    model = ShrinkModel.from_dict({"patient": "", **out})
    out["level_stats"] = level_stats(model, rows)
    out["train_lows"] = {str(h): int((rows.loc[rows["horizon"] == h, "target"] < LOW).sum())
                         for h in horizons}
    return out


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
    for patient, model in train_all(paths, a.train_frac,
                                    log=lambda m: print(m, flush=True)).items():
        (a.models_dir / f"{patient}.json").write_text(json.dumps(model, indent=2))
        mae = ", ".join(f"+{h} min {v:.1f}" for h, v in model["train_mae"].items())
        print(f"{patient}: mean {model['mean']:.0f} mg/dL, tau {model['tau']:.0f} min, "
              f"trained until {model['trained_until'][:16]}, training MAE {mae}", flush=True)
    print(f"\nSaved to {a.models_dir}. Replay each patient from its 'trained until' time, e.g.\n"
          f"  docker compose run --rm replayer <patient> --speed 3600 --start <trained until>")


if __name__ == "__main__":
    main()