"""Evaluate the shrink model's low alert on each patient's test period.

    python3 -m ml.alerts [HUPA0001P ...] [--train-frac 0.7]

Trains each patient exactly as ml.train does (first --train-frac of the historic glucose span),
then forecasts every later Libre historic reading from what a live system knew at
target time - horizon (available_at). A reading below 70 mg/dL is a low; an alert is a forecast
flagged by the model. Counted per reading, not per low episode.

Compared, on the same forecasts:
- range@L:  alert if the low end of the range (training error quantile L) is below 70.
            `chosen` is the level ml.train picked on the training period.
- shrink:   alert if the shrink forecast itself is below 70
- last:     alert if the latest known reading is below 70

Counts are pooled over patients (lows are rare, so per-patient rates are mostly noise).
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from ml.evaluate import PATIENTS as MEDTRONIC
from ml.model import LOW, ShrinkModel
from ml.train import LEVELS, ROOT, read_glucose, train_patient, training_rows


def test_forecasts(path, train_frac):
    """Test-period forecasts with every alert variant, or None if the patient is skipped."""
    readings = read_glucose(path)
    d = train_patient(readings, train_frac)
    if d is None:
        return None, None
    model = ShrinkModel.from_dict({"patient": path.stem, **d})
    hist = readings[readings["signal"] == "glucose"]
    rows = training_rows(readings, hist[hist["timestamp"] >= model.trained_until], model.horizons)
    if rows.empty:
        return None, d
    rows.insert(0, "patient", path.stem)
    rows["pred"] = [model.predict(r.last, r.glucose_age_min, r.horizon)
                    for r in rows.itertuples(index=False)]
    for level in LEVELS:
        rows[f"range@{level:g}"] = [model.low_alert(r.last, r.glucose_age_min, r.horizon, level)
                                    for r in rows.itertuples(index=False)]
    rows["chosen"] = [model.low_alert(r.last, r.glucose_age_min, r.horizon)
                      for r in rows.itertuples(index=False)]
    rows["shrink"] = rows["pred"] < LOW
    rows["last_low"] = rows["last"] < LOW
    return rows, d


def scores(f, methods):
    """Pooled lows caught and alert precision per horizon and method."""
    out = []
    for h, d in f.groupby("horizon"):
        low = d["target"] < LOW
        for m in methods:
            alert = d[m].astype(bool)
            tp = int((alert & low).sum())
            out.append({"horizon": h, "method": m, "forecasts": len(d), "lows": int(low.sum()),
                        "caught": tp,
                        "recall_%": 100 * tp / low.sum() if low.any() else np.nan,
                        "precision_%": 100 * tp / alert.sum() if alert.any() else np.nan,
                        "flagged_%": 100 * alert.mean()})
    return pd.DataFrame(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("patients", nargs="*", help="patient IDs (default: every event table)")
    ap.add_argument("--events-dir", default=ROOT / "data" / "processed" / "events", type=Path)
    ap.add_argument("--train-frac", type=float, default=0.7)
    ap.add_argument("--out", default=ROOT / "data" / "processed" / "forecast" / "alerts.csv",
                    type=Path)
    a = ap.parse_args()

    paths = ([a.events_dir / f"{p}.csv" for p in a.patients] if a.patients
             else sorted(a.events_dir.glob("HUPA*P.csv")))
    frames, chosen = [], []
    for path in paths:
        f, d = test_forecasts(path, a.train_frac)
        if f is None:
            print(f"{path.stem}: skipped (too little historic glucose)", flush=True)
            continue
        frames.append(f)
        chosen.append({"patient": path.stem, **{f"level_{h}": v for h, v in d["alert_level"].items()},
                       **{f"train_lows_{h}": v for h, v in d["train_lows"].items()},
                       **{f"test_lows_{h}": int((g["target"] < LOW).sum())
                          for h, g in f.groupby("horizon")}})
    f = pd.concat(frames, ignore_index=True)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    f.to_csv(a.out, index=False)

    methods = [f"range@{level:g}" for level in LEVELS] + ["chosen", "shrink", "last_low"]
    pd.set_option("display.width", 200)
    print("\nAlert level chosen on training (F1), and lows per period:")
    print(pd.DataFrame(chosen).to_string(index=False))
    for name, sub in (("All patients", f), ("The 6 Medtronic patients of ml.evaluate",
                                            f[f["patient"].isin(MEDTRONIC)])):
        if sub.empty:
            continue
        print(f"\n{name}, test period, pooled ({sub['patient'].nunique()} patients):")
        print(scores(sub, methods).round(1).to_string(index=False))
    print(f"\nForecasts written to {a.out}")


if __name__ == "__main__":
    main()
