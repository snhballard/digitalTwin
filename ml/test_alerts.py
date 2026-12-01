import json

import numpy as np
import pandas as pd
import pytest

from ml.baselines import shrink
from ml.model import ShrinkModel
from ml.train import choose_alert_level, error_quantiles


def rows(n=2000, mean=150.0, tau=200.0, seed=0):
    """Forecast rows whose error grows with the age of the last reading."""
    rng = np.random.default_rng(seed)
    d = pd.DataFrame({"last": rng.uniform(50, 300, n), "glucose_age_min": rng.uniform(0, 300, n),
                      "horizon": rng.choice([30, 60], n)})
    pred = shrink(d["last"], d["glucose_age_min"], d["horizon"], mean, tau)
    d["target"] = pred + rng.normal(0, 10 + d["glucose_age_min"] / 5)
    return d


def model(d, mean=150.0, tau=200.0):
    q = error_quantiles(d, mean, tau)
    return ShrinkModel(patient="P", mean=mean, tau=tau, trained_until=pd.Timestamp("2020-01-01"),
                       error_quantiles=json.loads(json.dumps(q)))   # survives the JSON file


def test_range_is_wider_for_older_readings():
    m = model(rows())
    fresh = m.predict_range(150, 10, 30)
    old = m.predict_range(150, 280, 30)
    assert fresh[0] < m.predict(150, 10, 30) < fresh[1]
    assert old[1] - old[0] > 2 * (fresh[1] - fresh[0])


def test_range_covers_about_the_stated_share():
    d, m = rows(), model(rows())
    low, high = zip(*(m.predict_range(r.last, r.glucose_age_min, r.horizon, 0.1)
                      for r in d.itertuples(index=False)))
    low, high = np.array(low), np.array(high)
    inside = ((d["target"].to_numpy() >= low) & (d["target"].to_numpy() <= high)).mean()
    assert inside == pytest.approx(0.8, abs=0.03)


def test_low_alert_uses_the_chosen_level():
    d = rows()
    m = model(d)
    m.alert_level = choose_alert_level(m, d)
    assert set(m.alert_level) == {"30", "60"}
    # A low reading that is fresh alerts; a normal fresh one does not
    assert m.low_alert(60, 5, 30)
    assert not m.low_alert(160, 5, 30)
    # A smaller level sits further into the tail: a lower low end, so at least as many alerts
    assert m.low_alert(110, 200, 60, level=0.05) >= m.low_alert(110, 200, 60, level=0.3)


def test_model_without_range_says_so():
    m = ShrinkModel(patient="P", mean=150, tau=100, trained_until=pd.Timestamp("2020-01-01"))
    with pytest.raises(ValueError, match="retrain"):
        m.predict_range(150, 10, 30)
