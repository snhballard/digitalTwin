"""Fit tau_insulin and tau_carbs per patient, and one shared pair, by glucose forecast error.

    python -m twin.fit_tau [HUPA0001P ...] [--horizon 60] [--out data/processed/tau_grid.csv]

Proxy forecaster (a stand-in until the real ML model exists): from a real glucose reading at
time t, predict the change to the real reading closest to t + horizon (within 5 min; the
actual gap is used, nothing is interpolated) with a per-patient linear regression on
  - the glucose trend: change since the real reading ~15 min before t,
  - insulin absorbed in [t, t + gap] from everything delivered up to t,
  - carbs absorbed in [t, t + gap] from every meal logged up to t.
Only the two absorbed amounts depend on tau, so the tau with the lowest error is the one
whose absorption timing best explains the glucose changes.

Leakage: only events with timestamp <= t are used, and basal delivery is cut off at t.
Every historic glucose reading is used as an origin, without the Libre delivery delay
(`available_at`): that delay changes how old the latest glucose is in a live system, not
how fast insulin is absorbed. The real forecaster must still respect `available_at`.

Splits, per patient and by time: the last 20% of the window is the test period and is
never touched here. The first 80% is cut into 5 blocks; folds train on blocks [0, k) and
validate on block k, for k = 2, 3, 4. A patient's score is the RMSE over all validation
points. The first 6 h are a warm-up and are not used as origins.

The shared pair minimises the mean over patients of RMSE / RMSE at the Hovorka defaults,
so every patient counts equally (HUPA0027P has 40x more readings than most).
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from replayer.replay import STATE_SIGNALS, read_events
from twin.state import NEGLIGIBLE, Params, PatientState

ROOT = Path(__file__).resolve().parents[1]
EVENTS = ROOT / "data" / "processed" / "events"
TAU_INSULIN = np.arange(20, 121, 5.0)
TAU_CARBS = np.arange(10, 91, 5.0)
DEFAULT = Params()
MATCH_TOL = 5.0      # min; max distance of the target / trend reading from its ideal time
TREND_GAP = 15.0     # min; Libre historic cadence
WARMUP = 6 * 60.0    # min
TEST_SHARE = 0.2
BLOCKS = 5
MIN_EVENTS = {"glucose": 500, "bolus": 10, "carbs": 10}


def on_board_v(t, tau):
    """Vectorised twin.state.on_board."""
    t = np.asarray(t, dtype=float)
    x = np.maximum(t, 0) / tau
    return np.where(t > 0, (1 + x) * np.exp(-x), (t == 0).astype(float))


def integral_v(u, tau):
    """Vectorised twin.state.on_board_integral."""
    x = np.maximum(np.asarray(u, dtype=float), 0) / tau
    return tau * (2 - (2 + x) * np.exp(-x))


def to_min(ts, epoch):
    return (pd.to_datetime(ts) - epoch) / pd.Timedelta(minutes=1)


def delivery(events, epoch=None):
    """Run insulin and carb events through a PatientState and return what it delivered.

    Returns (epoch, insulin_doses, insulin_segments, meals), times in minutes since epoch
    (default: the first event): doses and meals are (time, amount); segments are
    (start, end, amount per min), with end = inf while still running at the last event.
    """
    epoch = events["timestamp"].min() if epoch is None else epoch
    state = PatientState()
    for ev in events.sort_values("timestamp", kind="stable").itertuples(index=False):
        detail = ev.detail if isinstance(ev.detail, str) else None
        state.update(ev.timestamp, ev.signal, ev.value, detail)
    doses = np.array([(to_min(t, epoch), u) for t, u, _ in state.doses]).reshape(-1, 2)
    segs = np.array([(to_min(s, epoch), to_min(e, epoch) if e is not None else np.inf, r)
                     for s, e, r, _ in state.segments]).reshape(-1, 3)
    meals = np.array([(to_min(t, epoch), g) for t, g in state.meals]).reshape(-1, 2)
    return epoch, doses, segs, meals


def on_board_at(x, t, doses, segs, tau):
    """Amount still on board at times x from what was delivered up to times t (t sorted).

    Equals PatientState(...).insulin_on_board(x) summed when x == t; with x > t it projects
    what was delivered up to t forward, with no further delivery.
    """
    out = np.zeros(len(t))
    span = NEGLIGIBLE * tau
    for td, amount in doses:
        lo = np.searchsorted(t, td, side="left")          # t >= td
        hi = np.searchsorted(t, td + span, side="left")
        out[lo:hi] += amount * on_board_v(x[lo:hi] - td, tau)
    for start, end, rate in segs:
        lo = np.searchsorted(t, start, side="right")      # t > start
        hi = np.searchsorted(t, end + span, side="left")
        xx, until = x[lo:hi], np.minimum(end, t[lo:hi])
        out[lo:hi] += rate * (integral_v(xx - start, tau) - integral_v(xx - until, tau))
    return out


def absorbed(t, gap, doses, segs, tau):
    """Amount absorbed in [t, t + gap] from what was delivered up to t."""
    return on_board_at(t, t, doses, segs, tau) - on_board_at(t + gap, t, doses, segs, tau)


def nearest(times, targets):
    """Index of the reading nearest each target time, or -1 if none within MATCH_TOL."""
    i = np.clip(np.searchsorted(times, targets), 1, len(times) - 1)
    left, right = times[i - 1], times[i]
    j = np.where(np.abs(targets - left) <= np.abs(right - targets), i - 1, i)
    return np.where(np.abs(times[j] - targets) <= MATCH_TOL, j, -1)


def build_origins(events, horizon):
    """Forecast origins with target, trend, fold and the tau-free inputs."""
    epoch = events["timestamp"].min()
    epoch, doses, segs, meals = delivery(events[events["signal"] != "glucose"], epoch)
    g = events[events["signal"] == "glucose"].sort_values("timestamp")
    gt, gv = to_min(g["timestamp"], epoch).to_numpy(), g["value"].to_numpy(float)
    target, prev = nearest(gt, gt + horizon), nearest(gt, gt - TREND_GAP)
    ok = (target >= 0) & (prev >= 0) & (gt >= gt[0] + WARMUP)
    i = np.flatnonzero(ok)
    o = pd.DataFrame({"t": gt[i], "gap": gt[target[i]] - gt[i], "g": gv[i],
                      "y": gv[target[i]] - gv[i], "trend": gv[i] - gv[prev[i]]})
    # Time blocks over the first 80% of the window; the rest is the untouched test period
    t0, t1 = gt[0], gt[0] + (1 - TEST_SHARE) * (gt[-1] - gt[0])
    o = o[o["t"] + o["gap"] < t1].reset_index(drop=True)   # targets must lie before the test
    o["block"] = np.minimum(((o["t"] - t0) / (t1 - t0) * BLOCKS).astype(int), BLOCKS - 1)
    return o, doses, segs, meals


def cv_rmse(X, y, block):
    """RMSE over forward-chaining folds (train on blocks < k, validate on block k)."""
    sse, n = 0.0, 0
    for k in range(2, BLOCKS):
        tr, va = block < k, block == k
        if tr.sum() < X.shape[1] * 10 or not va.any():
            continue
        coef, *_ = np.linalg.lstsq(X[tr], y[tr], rcond=None)
        sse += float(((X[va] @ coef - y[va]) ** 2).sum())
        n += int(va.sum())
    return np.sqrt(sse / n) if n else np.nan, n


def fit_patient(events, horizon):
    o, doses, segs, meals = build_origins(events, horizon)
    t, gap = o["t"].to_numpy(), o["gap"].to_numpy()
    ins = {ti: absorbed(t, gap, doses, segs, ti) for ti in TAU_INSULIN}
    carb = {tc: absorbed(t, gap, meals, np.empty((0, 3)), tc) for tc in TAU_CARBS}
    base = np.column_stack([np.ones(len(o)), o["trend"]])
    y, block = o["y"].to_numpy(), o["block"].to_numpy()

    rows = []
    for ti in TAU_INSULIN:
        for tc in TAU_CARBS:
            rmse, n = cv_rmse(np.column_stack([base, ins[ti], carb[tc]]), y, block)
            rows.append({"tau_insulin": ti, "tau_carbs": tc, "rmse": rmse, "n_val": n})
    grid = pd.DataFrame(rows)
    glucose_only, _ = cv_rmse(base, y, block)

    # Coefficients at the best pair, on all non-test origins: insulin should lower glucose
    best = grid.loc[grid["rmse"].idxmin()]
    X = np.column_stack([base, ins[best["tau_insulin"]], carb[best["tau_carbs"]]])
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    return grid, {"glucose_only": glucose_only, "n_origins": len(o),
                  "coef_insulin": coef[2], "coef_carbs": coef[3]}


def eligible(events):
    counts = events["signal"].value_counts()
    return all(counts.get(s, 0) >= n for s, n in MIN_EVENTS.items())


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("patients", nargs="*", help="patient IDs (default: all eligible)")
    ap.add_argument("--horizon", type=float, default=60.0, help="forecast horizon, minutes")
    ap.add_argument("--events-dir", type=Path, default=EVENTS)
    ap.add_argument("--out", type=Path, default=ROOT / "data" / "processed" / "tau_grid.csv")
    a = ap.parse_args()

    paths = ([a.events_dir / f"{p}.csv" for p in a.patients] if a.patients
             else sorted(a.events_dir.glob("HUPA*P.csv")))
    grids, summary = [], []
    for path in paths:
        events = read_events(path, STATE_SIGNALS | {"glucose"})
        if not eligible(events):
            print(f"{path.stem}: skipped (needs >= {MIN_EVENTS})")
            continue
        grid, info = fit_patient(events, a.horizon)
        grid.insert(0, "patient", path.stem)
        grids.append(grid)
        best = grid.loc[grid["rmse"].idxmin()]
        default = grid[(grid["tau_insulin"] == DEFAULT.tau_insulin)
                       & (grid["tau_carbs"] == DEFAULT.tau_carbs)]["rmse"].iloc[0]
        near = grid[grid["rmse"] <= best["rmse"] * 1.01]   # within 1% of the best
        summary.append({
            "patient": path.stem, "n_origins": info["n_origins"], "n_val": int(best["n_val"]),
            "tau_insulin": best["tau_insulin"], "tau_carbs": best["tau_carbs"],
            "ins_1pct": f"{near['tau_insulin'].min():.0f}-{near['tau_insulin'].max():.0f}",
            "carb_1pct": f"{near['tau_carbs'].min():.0f}-{near['tau_carbs'].max():.0f}",
            "rmse_best": best["rmse"], "rmse_default": default,
            "rmse_glucose_only": info["glucose_only"],
            "gain_vs_default_%": 100 * (1 - best["rmse"] / default),
            "coef_insulin": info["coef_insulin"], "coef_carbs": info["coef_carbs"],
        })

    if not grids:
        return
    grid = pd.concat(grids, ignore_index=True)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    grid.to_csv(a.out, index=False)

    # Shared pair: mean over patients of RMSE relative to the patient's RMSE at the defaults
    rel = grid.merge(pd.DataFrame(summary)[["patient", "rmse_default"]], on="patient")
    rel["rel"] = rel["rmse"] / rel["rmse_default"]
    shared = rel.groupby(["tau_insulin", "tau_carbs"])["rel"].mean()
    (si, sc), sval = shared.idxmin(), shared.min()

    s = pd.DataFrame(summary)
    s["rmse_shared"] = [grid[(grid["patient"] == p) & (grid["tau_insulin"] == si)
                             & (grid["tau_carbs"] == sc)]["rmse"].iloc[0] for p in s["patient"]]
    pd.set_option("display.width", 200)
    print(f"\nHorizon {a.horizon:.0f} min; RMSE in mg/dL over forward-chaining validation folds "
          f"(test period untouched). Defaults: tau_insulin={DEFAULT.tau_insulin:.0f}, "
          f"tau_carbs={DEFAULT.tau_carbs:.0f}. *_1pct = tau range within 1% of the best RMSE.")
    print(s.round(3).to_string(index=False))
    print(f"\nShared pair: tau_insulin={si:.0f}, tau_carbs={sc:.0f}; mean RMSE "
          f"{100 * (1 - sval):.2f}% below the defaults "
          f"(per-patient best: {s['gain_vs_default_%'].mean():.2f}% below).")
    print(f"Full grid written to {a.out}")


if __name__ == "__main__":
    main()
