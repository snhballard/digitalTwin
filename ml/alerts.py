"""Evaluate the shrink model's low alert on each patient's test period, for every level.

    python3 -m ml.alerts [HUPA0001P ...] [--train-frac 0.7]

Trains every patient exactly as ml.train does (first --train-frac of the historic glucose span,
shared default level chosen on training data), then forecasts every later Libre historic
reading from what a live system knew at target time - horizon (available_at). A reading below
70 mg/dL is a low; counted per reading, not per low episode.

Compared, on the same forecasts:
- range@L:  alert if the low end of the range (training error quantile L) is below 70. This is
            the sweep behind the dashboard slider; `default` is the level ml.train picked.
- shrink:   alert if the shrink forecast itself is below 70
- last:     alert if the latest known reading is below 70

Writes the test sweep (pooled and per patient) to data/processed/forecast/alert_sweep.csv for
the trade-off figure, and the same sweep split by the age of the latest known reading at
forecast time to alert_by_age.csv: how much of the alert quality is lost to stale data. Pooled counts are dominated by HUPA0027P (over half of all lows), so the
mean over patients is printed as well.
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from ml.baselines import AGE_BINS, AGE_LABELS
from ml.evaluate import PATIENTS as MEDTRONIC
from ml.model import LOW, ShrinkModel
from ml.train import LEVELS, ROOT, read_glucose, train_all, training_rows


def test_forecasts(path, d):
    """Test-period forecasts with every alert variant for one trained patient."""
    readings = read_glucose(path)
    model = ShrinkModel.from_dict(d)
    hist = readings[readings["signal"] == "glucose"]
    rows = training_rows(readings, hist[hist["timestamp"] >= model.trained_until], model.horizons)
    if rows.empty:
        return rows
    rows.insert(0, "patient", path.stem)
    rows["pred"] = [model.predict(r.last, r.glucose_age_min, r.horizon)
                    for r in rows.itertuples(index=False)]
    for level in LEVELS:
        rows[f"range@{level:g}"] = [model.low_alert(r.last, r.glucose_age_min, r.horizon, level)
                                    for r in rows.itertuples(index=False)]
    rows["default"] = rows[f"range@{model.default_level:g}"]
    rows["shrink"] = rows["pred"] < LOW
    rows["last_low"] = rows["last"] < LOW
    return rows


def counts(d, method):
    low, alert = d["target"] < LOW, d[method].astype(bool)
    return {"forecasts": len(d), "lows": int(low.sum()), "alerts": int(alert.sum()),
            "caught": int((alert & low).sum())}


def rates(c):
    return {"recall_%": 100 * c["caught"] / c["lows"] if c["lows"] else np.nan,
            "precision_%": 100 * c["caught"] / c["alerts"] if c["alerts"] else np.nan,
            "flagged_%": 100 * c["alerts"] / c["forecasts"] if c["forecasts"] else np.nan}


def sweep(f, methods):
    """Per horizon and method: pooled counts and rates, plus rates averaged over patients."""
    out = []
    for h, d in f.groupby("horizon"):
        for m in methods:
            c = counts(d, m)
            per_patient = pd.DataFrame([rates(counts(g, m)) for _, g in d.groupby("patient")])
            out.append({"horizon": h, "method": m, **c, **rates(c),
                        **{f"mean_{k}": per_patient[k].mean() for k in per_patient}})
    return pd.DataFrame(out)


def by_age(f, methods):
    """Pooled counts and rates per horizon, age of the latest known reading and method."""
    age = pd.cut(f["glucose_age_min"], AGE_BINS, labels=AGE_LABELS, right=False)
    out = []
    for (h, a), d in f.groupby(["horizon", age], observed=True):
        base = (d["target"] < LOW).mean()
        for m in methods:
            r = rates(c := counts(d, m))
            out.append({"horizon": h, "age": a, "method": m, **c, **r, "low_%": 100 * base,
                        "lift": r["precision_%"] / (100 * base) if base else np.nan})
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("patients", nargs="*", help="patient IDs (default: every event table)")
    ap.add_argument("--events-dir", default=ROOT / "data" / "processed" / "events", type=Path)
    ap.add_argument("--train-frac", type=float, default=0.7)
    ap.add_argument("--out-dir", default=ROOT / "data" / "processed" / "forecast", type=Path)
    a = ap.parse_args()

    paths = ([a.events_dir / f"{p}.csv" for p in a.patients] if a.patients
             else sorted(a.events_dir.glob("HUPA*P.csv")))
    models = train_all(paths, a.train_frac, log=lambda m: print(m, flush=True))
    frames = [test_forecasts(a.events_dir / f"{p}.csv", d) for p, d in models.items()]
    f = pd.concat([x for x in frames if not x.empty], ignore_index=True)
    default = next(iter(models.values()))["default_level"]

    methods = [f"range@{level:g}" for level in LEVELS] + ["default", "shrink", "last_low"]
    a.out_dir.mkdir(parents=True, exist_ok=True)
    f.to_csv(a.out_dir / "alerts.csv", index=False)
    pooled = sweep(f, methods).assign(patients="all")
    per_patient = pd.concat([sweep(g, methods).assign(patients=p) for p, g in f.groupby("patient")])
    pd.concat([pooled, per_patient]).to_csv(a.out_dir / "alert_sweep.csv", index=False)
    ages = by_age(f, methods)
    ages.to_csv(a.out_dir / "alert_by_age.csv", index=False)

    pd.set_option("display.width", 220)
    cols = ["horizon", "method", "lows", "caught", "recall_%", "precision_%", "flagged_%",
            "mean_recall_%", "mean_precision_%"]
    print(f"\nDefault level (chosen on training data): {default:g}")
    for name, sub in (("All patients", f),
                      ("The 6 Medtronic patients of ml.evaluate", f[f["patient"].isin(MEDTRONIC)])):
        if sub.empty:
            continue
        print(f"\n{name}, test period ({sub['patient'].nunique()} patients). Pooled counts; "
              "mean_* = average over patients with at least one low / alert:")
        print(sweep(sub, methods)[cols].round(1).to_string(index=False))
    print("\nAll patients, test period, split by the age of the latest known reading. "
          "lift = precision / share of lows (1 = no better than random alerts):")
    print(ages[ages["method"].isin(["default", "last_low"])]
          [["horizon", "age", "method", "forecasts", "low_%", "recall_%", "precision_%",
            "flagged_%", "lift"]].round(1).to_string(index=False))
    print(f"\nWritten to {a.out_dir / 'alerts.csv'}, {a.out_dir / 'alert_sweep.csv'} and "
          f"{a.out_dir / 'alert_by_age.csv'}")


if __name__ == "__main__":
    main()
