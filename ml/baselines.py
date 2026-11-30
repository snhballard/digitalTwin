"""Check the twin forecast against climatology baselines, and by age of the last reading.

    python3 -m ml.evaluate      # first: writes data/processed/forecast/
    python3 -m ml.baselines

At forecast time the latest glucose is often 1-4 h old, so the forecast reaches 1.5-4.5 h
past the last reading. Over that distance "glucose stays the same" is a weak baseline, and a
patient's own typical glucose can be a better guess. This adds, fitted on the training period
only (the split recorded in fitted.csv by ml.evaluate):

- mean:        the patient's mean glucose
- tod_mean:    the patient's mean glucose at the hour of the target (time of day is known ahead)
- shrink:      the last reading pulled toward the mean as it ages:
               mean + (last - mean) * exp(-(age + horizon) / tau), with tau fitted
- twin_shrink: the same applied to the twin forecast (twin_fit)

If twin_shrink beats shrink, the insulin and carb effect adds something on top of simply
trusting old readings less. It also prints the error by age of the last reading.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
AGE_BINS = [0, 30, 60, 120, 240, float("inf")]
AGE_LABELS = ["<30 min", "30-60 min", "1-2 h", "2-4 h", ">4 h"]
TAUS = range(20, 721, 20)  # minutes
MIN_HOUR_SAMPLES = 20
MODELS = ["last", "trend", "twin_fit", "mean", "tod_mean", "shrink", "twin_shrink"]


def climatology(train_glucose, train_times):
    """Mean glucose and mean per hour of day from training readings only.

    Hours with fewer than MIN_HOUR_SAMPLES readings use the overall mean.
    """
    g = pd.Series(np.asarray(train_glucose, dtype=float))
    hours = pd.Series(pd.to_datetime(train_times)).reset_index(drop=True).dt.hour
    mean = float(g.mean())
    stats = g.groupby(hours).agg(["mean", "count"])
    hourly = [float(stats.loc[h, "mean"]) if h in stats.index and stats.loc[h, "count"] >= MIN_HOUR_SAMPLES
              else mean for h in range(24)]
    return mean, hourly


def shrink(last, age, horizon, mean, tau):
    """Pull a forecast toward the mean as the information ages (tau in minutes)."""
    w = np.exp(-(np.asarray(age, dtype=float) + np.asarray(horizon, dtype=float)) / tau)
    return mean + (np.asarray(last, dtype=float) - mean) * w


def fit_shrink_tau(rows, mean, taus=TAUS):
    """tau with the lowest MAE on the given (training) rows. An empty set keeps the last value."""
    if len(rows) == 0:
        return float("inf")
    def score(tau):
        pred = shrink(rows["last"], rows["glucose_age_min"], rows["horizon"], mean, tau)
        return float(np.abs(pred - rows["target"].to_numpy()).mean())
    return float(min(taus, key=score))


def add_baselines(test, train, mean, hourly):
    """Add the climatology columns to the test forecasts. tau is fitted on `train` only."""
    tau = fit_shrink_tau(train, mean)
    out = test.copy()
    age, h = out["glucose_age_min"], out["horizon"]
    out["mean"] = mean
    out["tod_mean"] = [hourly[t.hour] for t in pd.to_datetime(out["target_time"])]
    out["shrink"] = shrink(out["last"], age, h, mean, tau)
    out["twin_shrink"] = shrink(out["twin_fit"], age, h, mean, tau)
    return out, tau


def by_age(f, models):
    """MAE per horizon and age-of-last-reading bin, with the number of forecasts."""
    f = f.assign(age=pd.cut(f["glucose_age_min"], AGE_BINS, labels=AGE_LABELS, right=False))
    rows = []
    for (h, age), d in f.groupby(["horizon", "age"], observed=True):
        row = {"horizon": h, "age": age, "n": len(d)}
        for m in models:
            row[m] = (d[m] - d["target"]).abs().mean()
        rows.append(row)
    return pd.DataFrame(rows)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--events-dir", default=ROOT / "data" / "processed" / "events", type=Path)
    ap.add_argument("--forecast-dir", default=ROOT / "data" / "processed" / "forecast", type=Path)
    a = ap.parse_args()

    from ml.evaluate import forecasts, make_queries, metrics
    from replayer.replay import STATE_SIGNALS, read_events
    from twin.forecast import Settings
    from twin.state import Params

    pd.set_option("display.width", 200)
    fitted = pd.read_csv(a.forecast_dir / "fitted.csv", parse_dates=["split"])
    all_f, all_m = [], []
    for _, info in fitted.iterrows():
        patient, split = info["patient"], info["split"]
        test = pd.read_csv(a.forecast_dir / f"{patient}.csv", parse_dates=["origin", "target_time"])
        events = read_events(a.events_dir / f"{patient}.csv",
                             STATE_SIGNALS | {"isf", "carb_ratio", "active_insulin"})
        g = events[(events["signal"] == "glucose") & events["value"].notna()
                   & (events["timestamp"] < split)]
        mean, hourly = climatology(g["value"], g["timestamp"])
        queries = make_queries(events, sorted(test["horizon"].unique()))
        train = forecasts(events, queries[queries["target_time"] < split], Params(),
                          Settings.from_events(events, until=split))
        f, tau = add_baselines(test, train, mean, hourly)
        all_f.append(f)
        m = metrics(f, MODELS)
        m.insert(0, "patient", patient)
        all_m.append(m)
        print(f"{patient}: mean glucose {mean:.0f} mg/dL (training), shrink tau {tau:.0f} min", flush=True)

    m = pd.concat(all_m, ignore_index=True)
    f = pd.concat(all_f, ignore_index=True)
    m.to_csv(a.forecast_dir / "baselines.csv", index=False)
    print("\nTest MAE (mg/dL) per patient:")
    print(m.pivot_table(index=["patient", "horizon"], columns="model", values="mae")[MODELS]
          .round(1).to_string())
    print("\nMean over patients (each patient weighs the same):")
    print(m.groupby(["horizon", "model"], sort=False)[["mae", "rmse", "low_recall", "low_precision"]]
          .mean().round(2).to_string())
    print("\nTest MAE (mg/dL) by age of the latest known glucose (all patients pooled):")
    print(by_age(f, MODELS).round(1).to_string(index=False))


if __name__ == "__main__":
    main()