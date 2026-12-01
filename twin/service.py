"""Digital twin service: subscribes to the sensor topics and publishes the patient state.

    python -m twin.service [--host localhost] [--on glucose]

Listens on `hupa/+/#` (see broker/README.md), keeps one twin.state.PatientState per patient,
and after every message whose signal is in --on (default: glucose) publishes the state
snapshot, retained, on `twin/<patient>/state`. If the patient has a trained model in --models
(ml/models/<patient>.json, from `python3 -m ml.train`), it also publishes the glucose forecast
with its range at every level and the default-level low alert, retained, on
`twin/<patient>/forecast` (format: broker/README.md).

Start the twin BEFORE the replayer: sensor messages are not retained, so anything published
while the twin is not subscribed is lost. A message with seq == 1 starts a new replay run and
resets that patient's state. Any other seq that does not follow the previous one is logged
as a gap (lost or reordered message).
"""
import argparse
import json
import math
import os
from pathlib import Path

import pandas as pd

from ml.model import load_models
from twin.state import Params, PatientState

SENSOR_FILTER = "hupa/+/#"
STATE_TOPIC = "twin/{patient}/state"
FORECAST_TOPIC = "twin/{patient}/forecast"
MODELS_DIR = Path(__file__).resolve().parents[1] / "ml" / "models"


def _json_safe(v):
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    if hasattr(v, "item"):          # numpy scalar -> Python scalar
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


def forecast_message(model, snap, now):
    """The forecast payload for one state snapshot, or None without a known glucose."""
    last, age = snap.get("glucose"), snap.get("glucose_age_min")
    if last is None or age is None:
        return None
    levels = model.levels
    forecasts = []
    for h in model.horizons:
        ranges = {f"{lv:g}": model.predict_range(last, age, h, lv) for lv in levels}
        forecasts.append({
            "horizon": h, "time": (now + pd.Timedelta(minutes=h)).isoformat(),
            "value": model.predict(last, age, h),
            "low": {k: r[0] for k, r in ranges.items()},
            "high": {k: r[1] for k, r in ranges.items()},
            "alert": model.low_alert(last, age, h)})
    return {
        "patient": model.patient, "time": now.isoformat(), "model": model.name,
        "trained_until": model.trained_until.isoformat(),
        "in_training_period": bool(now < model.trained_until),
        "last": last, "glucose_age_min": age,
        "levels": levels, "default_level": model.default_level,
        "alert": any(f["alert"] for f in forecasts),
        "forecasts": forecasts, "level_stats": model.level_stats}


class Twin:
    """The message handling, kept separate from MQTT so it can be tested without a broker."""

    def __init__(self, params=None, snapshot_on=("glucose",), log=print, models=None):
        self.params = params
        self.snapshot_on = set(snapshot_on)
        self.log = log
        self.models = models or {}   # patient -> ml.model.ShrinkModel
        self.patients = {}   # patient -> {"state", "last_seq", "messages", "gaps"}

    def handle(self, payload):
        """Process one sensor message (JSON text or bytes).

        Returns (topic, json text) of the state to publish, or None.
        """
        out = self.handle_all(payload)
        return out[0] if out else None

    def handle_all(self, payload):
        """Process one sensor message; returns every (topic, json text) to publish (maybe none)."""
        try:
            msg = json.loads(payload)
            patient, signal, seq = msg["patient"], msg["signal"], msg["seq"]
            ts = pd.Timestamp(msg["timestamp"])
        except (ValueError, KeyError, TypeError) as e:
            self.log(f"# ignoring malformed message ({e!r}): {str(payload)[:120]}")
            return []

        p = self.patients.get(patient)
        if p is None or seq == 1:                       # first message, or a new replay run
            p = self.patients[patient] = {"state": PatientState(self.params),
                                          "last_seq": 0, "messages": 0, "gaps": 0}
        if seq != p["last_seq"] + 1:
            p["gaps"] += 1
            self.log(f"# {patient}: expected seq {p['last_seq'] + 1}, got {seq} ({signal})")
        p["last_seq"] = seq
        p["messages"] += 1

        now = pd.Timestamp(msg["available_at"]) if msg.get("available_at") else ts
        value = float("nan") if msg.get("value") is None else msg["value"]
        p["state"].update(ts, signal, value, msg.get("detail"))

        if signal not in self.snapshot_on:
            return []
        snap = {k: _json_safe(v) for k, v in p["state"].snapshot(now).items()}
        out = [(STATE_TOPIC.format(patient=patient), json.dumps(snap, allow_nan=False))]
        model = self.models.get(patient)
        fc = forecast_message(model, snap, now) if model else None
        if fc:
            out.append((FORECAST_TOPIC.format(patient=patient),
                        json.dumps(fc, allow_nan=False, default=_json_safe)))
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default=os.environ.get("MQTT_HOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MQTT_PORT", 1883)))
    ap.add_argument("--on", default=os.environ.get("SNAPSHOT_ON", "glucose"),
                    help="comma-separated signals after which the state is published")
    ap.add_argument("--tau-insulin", type=float, default=Params.tau_insulin)
    ap.add_argument("--tau-carbs", type=float, default=Params.tau_carbs)
    ap.add_argument("--models", type=Path, default=Path(os.environ.get("ML_MODELS", MODELS_DIR)),
                    help="folder of trained models (python3 -m ml.train); none = no forecast")
    a = ap.parse_args()

    import paho.mqtt.client as mqtt  # imported here so the tests do not need paho

    models = load_models(a.models)
    print(f"# forecast models for {len(models)} patients from {a.models}"
          + ("" if models else " (run python3 -m ml.train to add them)"), flush=True)
    twin = Twin(Params(tau_insulin=a.tau_insulin, tau_carbs=a.tau_carbs),
                snapshot_on=a.on.split(","), models=models)
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="twin")

    def on_connect(c, userdata, flags, reason_code, properties):
        c.subscribe(SENSOR_FILTER, qos=1)
        print(f"# connected to {a.host}:{a.port}, subscribed to {SENSOR_FILTER}", flush=True)

    def on_message(c, userdata, m):
        for topic, body in twin.handle_all(m.payload):
            c.publish(topic, body, qos=1, retain=True)

    client.on_connect, client.on_message = on_connect, on_message
    client.connect_async(a.host, a.port, keepalive=60)   # keeps retrying until the broker is up
    try:
        client.loop_forever(retry_first_connection=True)
    except KeyboardInterrupt:
        pass
    for patient, p in twin.patients.items():
        print(f"# {patient}: {p['messages']} messages, {p['gaps']} gaps")


if __name__ == "__main__":
    main()