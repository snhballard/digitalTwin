"""Evaluate glucose forecasts on the replayed event tables, as a live system would see them.

    python -m ml.evaluate [HUPA0001P ...] [--horizons 30 60] [--train-frac 0.7]

For every real Libre historic reading at time T (the target) and every horizon h, a forecast
is made at t = T - h from the events with available_at <= t only. Nothing is interpolated:
targets are real readings. Each patient is split by time and everything is fitted on the
training period only; results are reported on the later test targets. The first 5 h are
dropped as warm-up.

Glucose alone cannot separate the two taus: meals and their boluses come together, so any
pair with tau_carbs close to tau_insulin forecasts about equally well. So `tau_insulin` is
fitted to the pump's own estimate of active bolus insulin (`active_insulin`, independent of
glucose), falling back to the Hovorka value when it does not match (correlation < 0.9), and
only `tau_carbs` is then fitted on glucose forecast error (MAE).
`--by timestamp` removes the Libre upload lag, as a reference for how much it costs.

Models:
- last:    the latest known glucose stays unchanged
- trend:   a line through the known readings of the 30 min up to the latest one
- twin:    last + effect of bolus insulin and carbs (twin.forecast.predict), Hovorka taus
- twin_fit: the same with tau_insulin from the pump and tau_carbs fitted on glucose
"""
import argparse
import bisect
import itertools
from pathlib import Path

import pandas as pd

from replayer.replay import ROOT, STATE_SIGNALS, read_events, replay
from twin.forecast import Settings, linear_trend, predict
from twin.state import Params, PatientState

# Medtronic patients with Bolus Wizard settings and historic glucose (0009: no glucose,
# 0010: only scans)
PATIENTS = ["HUPA0001P", "HUPA0003P", "HUPA0005P", "HUPA0006P", "HUPA0007P", "HUPA0016P"]
GLUCOSE = {"glucose", "glucose_scan"}
WARMUP = pd.Timedelta(hours=5)
TREND_WINDOW = pd.Timedelta(minutes=30)
LOW = 70
CLIP = (40, 400)  # Libre's reporting range is 40-500; forecasts beyond 400 are not credible
TAU_INSULIN = range(10, 181, 5)
TAU_CARBS = range(10, 121, 5)
MIN_PUMP_CORR = 0.9


def make_queries(events, horizons):
    """One row per (target reading, horizon); drops origins inside the warm-up."""
    g = events[(events["signal"] == "glucose") & events["value"].notna()]
    start = events["timestamp"].min()
    out = []
    for h in horizons:
        q = pd.DataFrame({"target_time": g["timestamp"].values, "target": g["value"].values,
                          "horizon": h})
        q["origin"] = q["target_time"] - pd.Timedelta(minutes=h)
        out.append(q[q["origin"] >= start + WARMUP])
    return pd.concat(out, ignore_index=True).sort_values("origin", kind="stable")


def forecasts(events, queries, params, settings, by="available_at"):
    """Replay events in arrival order and answer each query just before its origin passes."""
    state = PatientState(params)
    history = []  # known glucose readings (timestamp, value), sorted by timestamp
    rows = []
    qs = list(queries.itertuples(index=False))
    qi = 0

    def answer(q):
        if not history:
            return
        t0, g0 = history[-1]
        state._prune(q.origin)
        lo = bisect.bisect_right(history, (t0 - TREND_WINDOW, float("inf")))
        rows.append({
            "origin": q.origin, "target_time": q.target_time, "horizon": q.horizon,
            "target": q.target, "glucose_age_min": (q.origin - t0) / pd.Timedelta(minutes=1),
            "last": g0,
            "trend": linear_trend(history[lo:], t0, q.target_time, TREND_WINDOW),
            "twin": predict(state, t0, g0, q.target_time, settings, at=q.origin),
        })

    for clock, ev in replay(events, by=by):
        while qi < len(qs) and qs[qi].origin < clock:
            answer(qs[qi])
            qi += 1
        detail = ev.detail if isinstance(ev.detail, str) else None
        state.update(ev.timestamp, ev.signal, ev.value, detail)
        if ev.signal in GLUCOSE and pd.notna(ev.value):
            bisect.insort(history, (ev.timestamp, float(ev.value)))
    for q in qs[qi:]:
        answer(q)
    out = pd.DataFrame(rows)
    for col in ("last", "trend", "twin"):
        out[col] = out[col].clip(*CLIP)
    return out


def mae(f, col):
    return (f[col] - f["target"]).abs().mean()


def fit_tau_insulin(events, until=None, taus=TAU_INSULIN):
    """tau_insulin whose bolus insulin on board best matches the pump's `active_insulin` (RMSE).

    The pump logs its estimate when the Bolus Wizard is used, before the new bolus, so only
    earlier boluses count. Returns a dict with tau, rmse, corr, n and whether it is used:
    with a correlation below MIN_PUMP_CORR the pump's bookkeeping does not match ours
    (e.g. HUPA0003P, mostly dual/square boluses) and the Hovorka default is kept.
    """
    ev = events if until is None else events[events["timestamp"] < until]
    ev = ev[ev["signal"].isin(["bolus", "active_insulin"])].sort_values("timestamp", kind="stable")
    pump = ev[ev["signal"] == "active_insulin"]
    boluses = list(ev[ev["signal"] == "bolus"].itertuples(index=False))
    default = {"tau": Params().tau_insulin, "rmse": float("nan"), "corr": float("nan"),
               "n": len(pump), "used": False}
    if len(pump) < 2:
        return default
    best = None
    for tau in taus:
        state, i, est = PatientState(Params(tau_insulin=tau)), 0, []
        for t in pump["timestamp"]:
            while i < len(boluses) and boluses[i].timestamp < t:
                b = boluses[i]
                state.update(b.timestamp, "bolus", b.value,
                             b.detail if isinstance(b.detail, str) else None)
                i += 1
            est.append(state.insulin_on_board(t)["bolus"])
        est = pd.Series(est, index=pump.index)
        rmse = ((est - pump["value"]) ** 2).mean() ** 0.5
        if best is None or rmse < best["rmse"]:
            best = {"tau": float(tau), "rmse": rmse, "corr": est.corr(pump["value"]),
                    "n": len(pump), "used": True}
    if not best["corr"] >= MIN_PUMP_CORR:
        return {**default, "rmse": best["rmse"], "corr": best["corr"]}
    return best


def fit_tau_carbs(events, queries, settings, tau_insulin, by="available_at", taus=TAU_CARBS):
    """tau_carbs with the lowest twin MAE on the given (training) queries; returns (tau, MAE)."""
    best = None
    for tc in taus:
        p = Params(tau_insulin=tau_insulin, tau_carbs=tc)
        score = mae(forecasts(events, queries, p, settings, by), "twin")
        if best is None or score < best[1]:
            best = (float(tc), score)
    return best


def metrics(f, models):
    rows = []
    for (h, model) in itertools.product(sorted(f["horizon"].unique()), models):
        d = f[f["horizon"] == h]
        err = d[model] - d["target"]
        low = d["target"] < LOW
        pred_low = d[model] < LOW
        rows.append({
            "horizon": h, "model": model, "n": len(d),
            "mae": err.abs().mean(), "rmse": (err ** 2).mean() ** 0.5,
            "lows": int(low.sum()),
            "low_recall": (pred_low & low).sum() / low.sum() if low.any() else float("nan"),
            "low_precision": ((pred_low & low).sum() / pred_low.sum() if pred_low.any()
                              else float("nan")),
        })
    return pd.DataFrame(rows)


def evaluate(patient, events_dir, horizons, train_frac, by="available_at"):
    events = read_events(events_dir / f"{patient}.csv",
                         STATE_SIGNALS | {"isf", "carb_ratio", "active_insulin"})
    queries = make_queries(events, horizons)
    g = events.loc[events["signal"] == "glucose", "timestamp"]
    split = g.min() + train_frac * (g.max() - g.min())
    train, test = queries[queries["target_time"] < split], queries[queries["target_time"] >= split]
    settings = Settings.from_events(events, until=split)

    pump_fit = fit_tau_insulin(events, until=split)
    tau_carbs, train_mae = fit_tau_carbs(events, train, settings, pump_fit["tau"], by)
    params = Params(tau_insulin=pump_fit["tau"], tau_carbs=tau_carbs)
    f = forecasts(events, test, Params(), settings, by)
    f["twin_fit"] = forecasts(events, test, params, settings, by)["twin"].values
    f.insert(0, "patient", patient)
    m = metrics(f, ["last", "trend", "twin", "twin_fit"])
    m.insert(0, "patient", patient)
    info = {"patient": patient, "split": split, "tau_insulin": params.tau_insulin,
            "tau_insulin_from_pump": pump_fit["used"], "pump_corr": pump_fit["corr"],
            "pump_n": pump_fit["n"], "tau_carbs": params.tau_carbs, "train_mae": train_mae,
            "isf_median": pd.Series(settings.isf).median(),
            "cr_median": pd.Series(settings.cr).median(),
            "glucose_age_median": f["glucose_age_min"].median()}
    return f, m, info


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("patients", nargs="*", default=PATIENTS)
    ap.add_argument("--events-dir", default=ROOT / "data" / "processed" / "events", type=Path)
    ap.add_argument("--out-dir", default=ROOT / "data" / "processed" / "forecast", type=Path)
    ap.add_argument("--horizons", nargs="+", type=int, default=[30, 60], help="minutes")
    ap.add_argument("--train-frac", type=float, default=0.7)
    ap.add_argument("--by", default="available_at", choices=["available_at", "timestamp"],
                    help="timestamp = every reading arrives instantly (no lag): an upper "
                         "bound no live Libre system reaches, not a valid result")
    a = ap.parse_args()

    a.out_dir.mkdir(parents=True, exist_ok=True)
    pd.set_option("display.width", 200)
    all_m, infos = [], []
    for patient in a.patients:
        f, m, info = evaluate(patient, a.events_dir, a.horizons, a.train_frac, a.by)
        f.to_csv(a.out_dir / f"{patient}.csv", index=False)
        all_m.append(m)
        infos.append(info)
        source = "pump" if info["tau_insulin_from_pump"] else "default"
        print(f"{patient}: tau_insulin={info['tau_insulin']:.0f} ({source}, pump corr"
              f" {info['pump_corr']:.2f}, n={info['pump_n']}) tau_carbs={info['tau_carbs']:.0f}"
              f" ISF~{info['isf_median']:.0f} mg/dL/U CR~{info['cr_median']:.1f} g/U,"
              f" median glucose age at forecast {info['glucose_age_median']:.0f} min", flush=True)

    m = pd.concat(all_m, ignore_index=True)
    m.to_csv(a.out_dir / "metrics.csv", index=False)
    pd.DataFrame(infos).to_csv(a.out_dir / "fitted.csv", index=False)
    print("\nTest MAE (mg/dL) per patient:")
    print(m.pivot_table(index=["patient", "horizon"], columns="model", values="mae")
          [["last", "trend", "twin", "twin_fit"]].round(1).to_string())
    print("\nMean over patients (each patient weighs the same):")
    summary = m.groupby(["horizon", "model"], sort=False)[
        ["mae", "rmse", "low_recall", "low_precision"]].mean()
    summary["lows"] = m.groupby(["horizon", "model"], sort=False)["lows"].sum()
    print(summary.round(2).to_string())


if __name__ == "__main__":
    main()
