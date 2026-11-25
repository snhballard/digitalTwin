"""Digital twin service: subscribes to the sensor topics and publishes the patient state.

    python -m twin.service [--host localhost] [--on glucose]

Listens on `hupa/+/#` (see broker/README.md), keeps one twin.state.PatientState per patient,
and after every message whose signal is in --on (default: glucose) publishes the state
snapshot, retained, on `twin/<patient>/state`.

Start the twin BEFORE the replayer: sensor messages are not retained, so anything published
while the twin is not subscribed is lost. A message with seq == 1 starts a new replay run and
resets that patient's state. Any other seq that does not follow the previous one is logged
as a gap (lost or reordered message).
"""
import argparse
import json
import math
import os

import pandas as pd

from twin.state import Params, PatientState

SENSOR_FILTER = "hupa/+/#"
STATE_TOPIC = "twin/{patient}/state"


def _json_safe(v):
    if isinstance(v, pd.Timestamp):
        return v.isoformat()
    if hasattr(v, "item"):          # numpy scalar -> Python scalar
        v = v.item()
    if isinstance(v, float) and math.isnan(v):
        return None
    return v


class Twin:
    """The message handling, kept separate from MQTT so it can be tested without a broker."""

    def __init__(self, params=None, snapshot_on=("glucose",), log=print):
        self.params = params
        self.snapshot_on = set(snapshot_on)
        self.log = log
        self.patients = {}   # patient -> {"state", "last_seq", "messages", "gaps"}

    def handle(self, payload):
        """Process one sensor message (JSON text or bytes).

        Returns (topic, json text) of the state to publish, or None.
        """
        try:
            msg = json.loads(payload)
            patient, signal, seq = msg["patient"], msg["signal"], msg["seq"]
            ts = pd.Timestamp(msg["timestamp"])
        except (ValueError, KeyError, TypeError) as e:
            self.log(f"# ignoring malformed message ({e!r}): {str(payload)[:120]}")
            return None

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

        if signal in self.snapshot_on:
            snap = {k: _json_safe(v) for k, v in p["state"].snapshot(now).items()}
            return STATE_TOPIC.format(patient=patient), json.dumps(snap, allow_nan=False)
        return None


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--host", default=os.environ.get("MQTT_HOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MQTT_PORT", 1883)))
    ap.add_argument("--on", default=os.environ.get("SNAPSHOT_ON", "glucose"),
                    help="comma-separated signals after which the state is published")
    ap.add_argument("--tau-insulin", type=float, default=Params.tau_insulin)
    ap.add_argument("--tau-carbs", type=float, default=Params.tau_carbs)
    a = ap.parse_args()

    import paho.mqtt.client as mqtt  # imported here so the tests do not need paho

    twin = Twin(Params(tau_insulin=a.tau_insulin, tau_carbs=a.tau_carbs),
                snapshot_on=a.on.split(","))
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="twin")

    def on_connect(c, userdata, flags, reason_code, properties):
        c.subscribe(SENSOR_FILTER, qos=1)
        print(f"# connected to {a.host}:{a.port}, subscribed to {SENSOR_FILTER}", flush=True)

    def on_message(c, userdata, m):
        out = twin.handle(m.payload)
        if out:
            c.publish(out[0], out[1], qos=1, retain=True)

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