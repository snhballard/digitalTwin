"""Per-patient forecast model for the live twin, loaded from ml/models/<patient>.json.

The files are written by ml/train.py. The model is age-aware shrinkage: the latest known glucose
is pulled toward the patient's mean as it ages. It also gives a range around the forecast (from
the training errors, wider for older readings) and a low alert: the low end of the range at
the model's `alert_level` is below 70 mg/dL. The formula is repeated here (and checked against
ml/baselines.py in the tests) so the twin container does not need the ml package.
"""
import bisect
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

LOW = 70.0   # mg/dL


@dataclass
class ShrinkModel:
    patient: str
    mean: float                      # mg/dL, patient mean over the training period
    tau: float                       # minutes
    trained_until: pd.Timestamp      # the model has only seen data before this time
    horizons: tuple = (30, 60)
    train_mae: dict = field(default_factory=dict)   # horizon (as text) -> MAE on the training period
    name: str = "shrink-v1"
    # {"age_edges": [30, 60, ...], "by_horizon": {"30": [{"0.1": err, ...} per age bin]}},
    # err = target - forecast on the training period
    error_quantiles: dict = None
    alert_level: dict = field(default_factory=dict)  # horizon (as text) -> lower-tail level

    def predict(self, last, age_min, horizon):
        """Forecast glucose `horizon` minutes ahead from a reading `age_min` minutes old."""
        return self.mean + (last - self.mean) * math.exp(-(age_min + horizon) / self.tau)

    def predict_range(self, last, age_min, horizon, level=0.1):
        """(low, high): the forecast plus the training error quantiles `level` and 1 - level."""
        if not self.error_quantiles:
            raise ValueError(f"{self.patient}: model has no error range, retrain with ml.train")
        q = self.error_quantiles
        row = q["by_horizon"][str(int(horizon))][bisect.bisect_right(q["age_edges"], age_min)]
        pred = self.predict(last, age_min, horizon)
        return pred + row[f"{level:g}"], pred + row[f"{round(1 - level, 6):g}"]

    def low_alert(self, last, age_min, horizon, level=None):
        """True if glucose could plausibly be below 70 mg/dL `horizon` minutes ahead."""
        level = self.alert_level[str(int(horizon))] if level is None else level
        return self.predict_range(last, age_min, horizon, level)[0] < LOW

    @classmethod
    def from_dict(cls, d):
        return cls(patient=d["patient"], mean=float(d["mean"]), tau=float(d["tau"]),
                   trained_until=pd.Timestamp(d["trained_until"]),
                   horizons=tuple(int(h) for h in d.get("horizons", (30, 60))),
                   train_mae=d.get("train_mae", {}), name=d.get("model", "shrink-v1"),
                   error_quantiles=d.get("error_quantiles"),
                   alert_level={k: float(v) for k, v in d.get("alert_level", {}).items()})


def load_models(directory):
    """All models in a folder, by patient ID. A missing folder gives no models."""
    directory = Path(directory)
    if not directory.is_dir():
        return {}
    models = {}
    for f in sorted(directory.glob("*.json")):
        m = ShrinkModel.from_dict(json.loads(f.read_text()))
        models[m.patient] = m
    return models