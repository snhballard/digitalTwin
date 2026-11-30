"""Per-patient forecast model for the live twin, loaded from ml/models/<patient>.json.

The files are written by ml/train.py. The model is age-aware shrinkage: the latest known glucose
is pulled toward the patient's mean as it ages. The formula is repeated here (and checked against
ml/baselines.py in the tests) so the twin container does not need the ml package.
"""
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd


@dataclass
class ShrinkModel:
    patient: str
    mean: float                      # mg/dL, patient mean over the training period
    tau: float                       # minutes
    trained_until: pd.Timestamp      # the model has only seen data before this time
    horizons: tuple = (30, 60)
    train_mae: dict = field(default_factory=dict)   # horizon (as text) -> MAE on the training period
    name: str = "shrink-v1"

    def predict(self, last, age_min, horizon):
        """Forecast glucose `horizon` minutes ahead from a reading `age_min` minutes old."""
        return self.mean + (last - self.mean) * math.exp(-(age_min + horizon) / self.tau)

    @classmethod
    def from_dict(cls, d):
        return cls(patient=d["patient"], mean=float(d["mean"]), tau=float(d["tau"]),
                   trained_until=pd.Timestamp(d["trained_until"]),
                   horizons=tuple(int(h) for h in d.get("horizons", (30, 60))),
                   train_mae=d.get("train_mae", {}), name=d.get("model", "shrink-v1"))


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