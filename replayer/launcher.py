"""Start replays on request, so a replay can be started from the dashboard instead of a terminal.

    python -m replayer.launcher

Runs as a service next to the twin. It publishes the patients it can replay, retained, on
`replay/patients`: a JSON list of {"patient", "trained_until"}, where `trained_until` is the end
of the patient's training data (from ml/models/<patient>.json, null without a model), so a
replay can start where the model has not seen the data. It subscribes to `replay/start` and
accepts

    {"patient": "HUPA0007P", "speed": 3600, "start": "2018-09-28T23:34:54", "end": null}

(all but `patient` optional, as for the publisher's --speed, --start and --end). For each valid
request it runs replayer/publisher.py for that patient as a child process and reports
"starting" on `replay/<patient>/status` until the publisher takes over. Pause, resume and stop
go to the publisher itself (`replay/<patient>/control`). A request for a patient that is already
replaying (playing or paused, also when started from a terminal) is refused. The broker is
unauthenticated, so anyone who can reach it can start replays: fine for a local demo only.
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pandas as pd

from replayer.publisher import STATUS_TOPIC
from replayer.replay import ROOT

START_TOPIC = "replay/start"
PATIENTS_TOPIC = "replay/patients"
STATUS_ALL = "replay/+/status"


def patients(events_dir, models_dir):
    """[{"patient", "trained_until"}] for every event table; trained_until is None without a model."""
    out = []
    for f in sorted(Path(events_dir).glob("HUPA*P.csv")):
        model = Path(models_dir) / f"{f.stem}.json"
        trained_until = json.loads(model.read_text()).get("trained_until") if model.is_file() else None
        out.append({"patient": f.stem, "trained_until": trained_until})
    return out


def publisher_args(request, known):
    """Check a start request and return the publisher's arguments. Raises ValueError if invalid.

    Only known patient IDs are accepted, so a request cannot point the publisher at another file.
    """
    if not isinstance(request, dict):
        raise ValueError("not a JSON object")
    patient = request.get("patient")
    if patient not in known:
        raise ValueError(f"unknown patient {patient!r}")
    args = [patient]
    speed = request.get("speed")
    if speed is not None:
        if isinstance(speed, bool) or not isinstance(speed, (int, float)) or not 0 < speed <= 1e6:
            raise ValueError(f"speed must be a number above 0, not {speed!r}")
        args += ["--speed", f"{speed:g}"]
    for key in ("start", "end"):
        value = request.get(key)
        if value is None:
            continue
        ts = pd.Timestamp(value) if isinstance(value, str) else pd.NaT
        if pd.isna(ts):
            raise ValueError(f"{key} must be a date and time, not {value!r}")
        args += [f"--{key}", ts.isoformat()]
    return args


class Launcher:
    """Which patients are replaying, and starting new replays. Safe to call from two threads."""

    RUNNING = ("playing", "paused")

    def __init__(self, known, spawn):
        self.known = set(known)
        self.spawn = spawn            # publisher args -> process with poll()
        self.status = {}              # patient -> latest state on replay/<patient>/status
        self.children = {}            # patient -> process started here
        self._lock = threading.Lock()

    def on_status(self, patient, state):
        with self._lock:
            self.status[patient] = state

    def _running(self, patient):
        child = self.children.get(patient)
        return (child is not None and child.poll() is None) or self.status.get(patient) in self.RUNNING

    def start(self, request):
        """Start a replay. Returns the publisher's arguments; raises ValueError if refused."""
        args = publisher_args(request, self.known)
        with self._lock:
            if self._running(args[0]):
                raise ValueError(f"{args[0]} is already replaying")
            self.children[args[0]] = self.spawn(args)
        return args

    def reap(self):
        """Forget finished children. Returns the patients whose publisher failed (exit code not 0)."""
        failed = []
        with self._lock:
            for patient, child in list(self.children.items()):
                code = child.poll()
                if code is not None:
                    del self.children[patient]
                    if code != 0:
                        failed.append(patient)
        return failed


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--events-dir", type=Path,
                    default=Path(os.environ.get("EVENTS_DIR", ROOT / "data" / "processed" / "events")))
    ap.add_argument("--models-dir", type=Path,
                    default=Path(os.environ.get("MODELS_DIR", ROOT / "ml" / "models")))
    ap.add_argument("--host", default=os.environ.get("MQTT_HOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MQTT_PORT", 1883)))
    a = ap.parse_args()

    import paho.mqtt.client as mqtt  # imported here so the tests do not need paho

    listing = patients(a.events_dir, a.models_dir)
    if not listing:
        print(f"# no event tables in {a.events_dir}: run notebooks/loader.py first", flush=True)
    env = {**os.environ, "EVENTS_DIR": str(a.events_dir), "MQTT_HOST": a.host, "MQTT_PORT": str(a.port)}
    launcher = Launcher([p["patient"] for p in listing],
                        lambda args: subprocess.Popen([sys.executable, "-m", "replayer.publisher", *args],
                                                      env=env))

    def status(patient, state, speed=None):
        body = json.dumps({"patient": patient, "state": state, "speed": speed})
        client.publish(STATUS_TOPIC.format(patient=patient), body, qos=1, retain=True)

    def on_connect(c, userdata, flags, reason_code, properties):
        c.subscribe([(START_TOPIC, 1), (STATUS_ALL, 1)])
        c.publish(PATIENTS_TOPIC, json.dumps(listing), qos=1, retain=True)
        print(f"# connected, {len(listing)} patients can be replayed", flush=True)

    def on_message(c, userdata, m):
        if m.topic != START_TOPIC:               # replay/<patient>/status
            try:
                launcher.on_status(m.topic.split("/")[1], json.loads(m.payload).get("state"))
            except (ValueError, AttributeError):
                pass
            return
        try:
            request = json.loads(m.payload)
            args = launcher.start(request)
        except ValueError as e:
            print(f"# refused start request {m.payload[:120]!r}: {e}", flush=True)
            return
        print(f"# starting replayer {' '.join(args)}", flush=True)
        status(args[0], "starting", request.get("speed"))

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="replay-launcher")
    client.on_connect, client.on_message = on_connect, on_message
    # If the launcher stops, the patient list is cleared, so the dashboard stops offering replays
    client.will_set(PATIENTS_TOPIC, b"", qos=1, retain=True)
    client.connect_async(a.host, a.port, keepalive=60)
    client.loop_start()                          # keeps retrying until the broker is up
    try:
        while True:
            time.sleep(1)
            for patient in launcher.reap():
                print(f"# replayer for {patient} failed", flush=True)
                status(patient, "stopped")       # it may have died before reporting anything
    except KeyboardInterrupt:
        client.publish(PATIENTS_TOPIC, b"", qos=1, retain=True).wait_for_publish(timeout=5)
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    main()
