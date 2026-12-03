"""Publish a patient's event table to the MQTT broker as if the readings were arriving live.

    python -m replayer.publisher HUPA0004P --speed 3600 --start 2018-07-10T00:00 --end 2018-07-12T00:00

The topic and message format are defined in broker/README.md. In short: one message per
event on `hupa/<patient>/<signal>`, a JSON object with patient, signal, seq, timestamp,
available_at, value, unit, source and detail.

A message with time T (`available_at`, or `timestamp` with --by timestamp) is published at
wall-clock time t0 + (T - T0) / speed, where T0 is --start (or the first event) and t0 is the
wall-clock start. Delays are computed from t0, so sleeps do not accumulate into drift. Without
--speed everything is published as fast as possible. The lateness of every publish is recorded
and summarised at the end, as evidence that the cadence was kept.

Pause, resume and stop: publish {"command": "pause"}, {"command": "resume"} or
{"command": "stop"} to `replay/<patient>/control` (the dashboard's buttons do this). While
paused nothing is published; on resume the schedule shifts by the paused time, so the replay
continues where it stopped instead of catching up. Stop ends the replay early. The replayer
reports "playing", "paused", "finished" or "stopped" (by the stop command, or when it dies) on
the retained topic `replay/<patient>/status`. replayer/launcher.py starts this script on request.
"""
import argparse
import json
import os
import threading
import time
from pathlib import Path

import pandas as pd

from replayer.replay import ROOT, read_events

TOPIC = "hupa/{patient}/{signal}"
CONTROL_TOPIC = "replay/{patient}/control"
STATUS_TOPIC = "replay/{patient}/status"
NAP = 0.2   # longest single sleep (s), so a pause takes effect promptly even at low speed


class Pause:
    """Pause and stop switch for stream(), flipped from another thread (the MQTT callback).

    `total` is the wall-clock time spent paused so far; stream() adds it to every due time.
    Once `stopped`, stream() returns before publishing anything else.
    """

    def __init__(self, clock=time.monotonic):
        self.clock, self.paused, self.total, self._since = clock, False, 0.0, None
        self.stopped = False
        self._cv = threading.Condition()

    def set(self, paused):
        """Pause (True) or resume (False). Returns whether anything changed."""
        with self._cv:
            if paused == self.paused:
                return False
            self.paused = paused
            if paused:
                self._since = self.clock()
            else:
                self.total += self.clock() - self._since
                self._cv.notify_all()
            return True

    def stop(self):
        """End the replay, also while paused. Returns whether anything changed."""
        with self._cv:
            if self.stopped:
                return False
            self.stopped = True
            if self.paused:                     # end the pause, so `total` counts it
                self.paused = False
                self.total += self.clock() - self._since
            self._cv.notify_all()
            return True

    def wait(self):
        """Block while paused, unless stopped."""
        with self._cv:
            while self.paused and not self.stopped:
                self._cv.wait()


def _clean(x):
    """pandas missing values (NaN, NaT, NA) become None, so they serialise as JSON null."""
    return None if pd.isna(x) else x


def _iso(ts):
    return None if pd.isna(ts) else ts.isoformat()


def make_message(patient, seq, row):
    """Return (topic, json string) for one event-table row, following broker/README.md."""
    value = _clean(row.value)
    payload = {
        "patient": patient,
        "signal": row.signal,
        "seq": seq,
        "timestamp": _iso(row.timestamp),
        "available_at": _iso(row.available_at),
        "value": None if value is None else float(value),
        "unit": _clean(row.unit),
        "source": _clean(row.source),
        "detail": _clean(row.detail),
    }
    return (TOPIC.format(patient=patient, signal=row.signal),
            json.dumps(payload, allow_nan=False))


def select(events, by="available_at", start=None, end=None, signals=None):
    """Return (events to publish in publish order, number skipped for having no `by` time)."""
    ev = events.dropna(subset=[by])
    skipped = len(events) - len(ev)
    if signals:
        ev = ev[ev["signal"].isin(signals)]
    if start is not None:
        ev = ev[ev[by] >= start]
    if end is not None:
        ev = ev[ev[by] <= end]
    return ev.sort_values([by, "timestamp"], kind="stable"), skipped


def stream(events, patient, publish, by="available_at", speed=None, t0=None, limit=None,
           clock=time.monotonic, sleep=time.sleep, pause=None):
    """Publish events in order. Returns (count, last publish result, lateness list in seconds).

    Lateness is measured against the schedule shifted by the time spent paused. Returns early,
    with the count published so far, once `pause` is stopped.
    """
    pause = pause or Pause(clock)
    count, last, late, wall0 = 0, None, [], None
    for row in events.itertuples(index=False):
        T = getattr(row, by)
        pause.wait()
        if pause.stopped:
            break
        if speed:
            if wall0 is None:
                wall0 = clock()
                t0 = T if t0 is None else t0
            while True:
                due = wall0 + pause.total + (T - t0).total_seconds() / speed
                delay = due - clock()
                if delay <= 0:
                    break
                sleep(min(delay, NAP))
                pause.wait()
                if pause.stopped:
                    break
            if pause.stopped:
                break
        count += 1
        topic, payload = make_message(patient, count, row)
        if speed:
            late.append(clock() - due)   # before publish, which only queues the message
        last = publish(topic, payload)
        if limit and count >= limit:
            break
    return count, last, late


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("patient", help="patient ID (e.g. HUPA0004P) or path to an event CSV")
    ap.add_argument("--events-dir", type=Path,
                    default=Path(os.environ.get("EVENTS_DIR", ROOT / "data" / "processed" / "events")))
    ap.add_argument("--host", default=os.environ.get("MQTT_HOST", "localhost"))
    ap.add_argument("--port", type=int, default=int(os.environ.get("MQTT_PORT", 1883)))
    ap.add_argument("--speed", type=float,
                    default=float(os.environ["REPLAY_SPEED"]) if "REPLAY_SPEED" in os.environ else None,
                    help="time scale, e.g. 3600 = 1 h per second; omit for as fast as possible")
    ap.add_argument("--by", default="available_at", choices=["available_at", "timestamp"])
    ap.add_argument("--start", type=pd.Timestamp, help="first time to replay, e.g. 2018-07-10T00:00")
    ap.add_argument("--end", type=pd.Timestamp, help="last time to replay")
    ap.add_argument("--signals", help="comma-separated signals to publish (default: all)")
    ap.add_argument("--qos", type=int, default=1, choices=[0, 1])
    ap.add_argument("--inflight", type=int, default=1000, help="max unacknowledged QoS 1 messages")
    ap.add_argument("--limit", type=int, help="stop after this many messages (smoke test)")
    a = ap.parse_args()

    import paho.mqtt.client as mqtt  # imported here so the tests do not need paho

    path = Path(a.patient) if a.patient.endswith(".csv") else a.events_dir / f"{a.patient}.csv"
    patient = path.stem
    signals = set(a.signals.split(",")) if a.signals else None
    events, skipped = select(read_events(path), a.by, a.start, a.end, signals)
    print(f"# {patient}: {len(events)} messages to publish"
          + (f", {skipped} skipped (never reached a live system)" if skipped else ""), flush=True)

    control, status_topic = CONTROL_TOPIC.format(patient=patient), STATUS_TOPIC.format(patient=patient)
    pause = Pause()

    def status(state):
        body = json.dumps({"patient": patient, "state": state, "speed": a.speed})
        return client.publish(status_topic, body, qos=1, retain=True)

    def on_connect(c, userdata, flags, reason_code, properties):
        c.subscribe(control, qos=1)

    def on_message(c, userdata, m):
        try:
            command = json.loads(m.payload)["command"]
        except (ValueError, KeyError, TypeError):
            print(f"# ignoring control message {m.payload[:80]!r}", flush=True)
            return
        if command == "stop" and pause.stop():
            print("# stopping", flush=True)   # main() reports "stopped" once stream() returns
        elif command in ("pause", "resume") and not pause.stopped and pause.set(command == "pause"):
            print(f"# {command}d", flush=True)
            status("paused" if pause.paused else "playing")

    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"replayer-{patient}")
    client.max_inflight_messages_set(a.inflight)
    client.on_connect, client.on_message = on_connect, on_message
    # If the replayer dies (Ctrl+C, container stopped), the broker marks the replay as stopped
    client.will_set(status_topic, json.dumps({"patient": patient, "state": "stopped", "speed": a.speed}),
                    qos=1, retain=True)
    try:
        client.connect(a.host, a.port, keepalive=60)
    except OSError as e:
        raise SystemExit(f"Cannot reach the broker at {a.host}:{a.port} ({e}). "
                         "Is it running? (docker compose up -d broker)")
    client.loop_start()
    status("playing")

    started = time.monotonic()
    count, last, late = stream(
        events, patient, lambda t, p: client.publish(t, p, qos=a.qos, retain=False),
        by=a.by, speed=a.speed, t0=a.start, limit=a.limit, pause=pause)
    if last is not None:
        last.wait_for_publish(timeout=60)
    elapsed = time.monotonic() - started - pause.total
    status("stopped" if pause.stopped else "finished").wait_for_publish(timeout=10)
    client.loop_stop()
    client.disconnect()

    paused = f", not counting {pause.total:.0f} s paused" if pause.total else ""
    stopped = "stopped early, " if pause.stopped else ""
    print(f"# {stopped}published {count} messages in {elapsed:.1f} s ({count / max(elapsed, 1e-9):.0f}/s"
          f"{paused}), qos={a.qos}")
    if late:
        s = pd.Series(late)
        print(f"# lateness (s) p50={s.quantile(.5):.4f} p95={s.quantile(.95):.4f} max={s.max():.4f}")
        if s.quantile(.95) > 1.0:
            print("# WARNING: the replay could not keep up at this speed. Lower --speed or --signals.")


if __name__ == "__main__":
    main()