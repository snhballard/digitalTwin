import numpy as np
import pandas as pd

from ml.baselines import add_baselines, by_age, climatology, fit_shrink_tau, shrink


def test_climatology_falls_back_to_the_mean_for_sparse_hours():
    g = [200.0] * 100 + [50.0] * 5
    times = pd.to_datetime(["2018-07-12 08:00"] * 100 + ["2018-07-12 09:00"] * 5)
    mean, hourly = climatology(g, times)
    assert abs(mean - (100 * 200 + 5 * 50) / 105) < 1e-9
    assert hourly[8] == 200.0
    assert hourly[9] == mean and hourly[0] == mean      # 5 readings is too few, 0 is none


def test_shrink_limits():
    assert abs(shrink(200, 0, 0, 150, 100) - 200) < 1e-9          # fresh reading: trust it
    assert abs(shrink(200, 10_000, 30, 150, 100) - 150) < 1e-6     # very old: the mean
    assert abs(shrink(200, 60, 30, 150, float("inf")) - 200) < 1e-9


def rows(n=400, tau=200.0, mean=150.0, seed=0):
    rng = np.random.default_rng(seed)
    d = pd.DataFrame({"last": rng.uniform(60, 300, n), "glucose_age_min": rng.uniform(0, 300, n),
                      "horizon": rng.choice([30, 60], n)})
    d["target"] = shrink(d["last"], d["glucose_age_min"], d["horizon"], mean, tau)
    return d


def test_fit_recovers_tau_and_uses_only_training_rows():
    train = rows(tau=200.0)
    assert fit_shrink_tau(train, 150.0) == 200.0
    test = rows(tau=20.0, seed=1).assign(
        target_time=pd.Timestamp("2018-07-12 10:00"), twin_fit=lambda d: d["last"])
    out, tau = add_baselines(test, train, 150.0, [150.0] * 24)
    assert tau == 200.0                                  # not influenced by the test rows
    assert {"mean", "tod_mean", "shrink", "twin_shrink"} <= set(out.columns)


def test_by_age_bins():
    f = pd.DataFrame({"glucose_age_min": [10, 45, 90, 200, 500], "horizon": 30,
                      "target": 100.0, "last": [110, 110, 110, 110, 110]})
    out = by_age(f, ["last"])
    assert list(out["n"]) == [1, 1, 1, 1, 1]
    assert list(out["age"]) == ["<30 min", "30-60 min", "1-2 h", "2-4 h", ">4 h"]
    assert (out["last"] == 10).all()