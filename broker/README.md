# Message broker: topics and messages

This is the agreed contract between the replayer (publisher), the twin, the ML component
and the dashboard (subscribers). **Do not invent other topic names or payload fields.** If
something is missing, change this file in a pull request first.

The broker is Eclipse Mosquitto 2 (`docker compose up -d broker`, port 1883, config in
`broker/mosquitto.conf`). It is anonymous and unencrypted, which is acceptable for a local
demo and is listed as a limitation in the report.

## Why a broker

The replayer plays the role of the real devices (Libre, pump, Fitbit). The twin must receive
their readings over a network and know nothing about the files they came from. This keeps
the replayer and its consumers fully decoupled (Step 2), lets the twin, ML and dashboard
subscribe to the same stream independently (Steps 3-5), and lets each component run as its
own container (Step 6).

## Topic design

```
hupa/<patient>/<signal>        raw sensor readings, published by the replayer
twin/<patient>/state           derived state, published by the twin
twin/<patient>/forecast        glucose forecast, range and low alert, published by the twin
replay/<patient>/control       pause / resume / stop commands for the replayer (from the dashboard)
replay/<patient>/status        replay state, published by the replayer and launcher (retained)
replay/start                   requests to start a replay, for the launcher (from the dashboard)
replay/patients                patients the launcher can replay (retained)
```

- `<patient>` is the folder name, e.g. `HUPA0004P`.
- `<signal>` is exactly the `signal` value from the event table written by
  `notebooks/loader.py` (the same names as in `twin/state.py`). Nothing is renamed.
- **One topic per signal per patient, one message per reading.** This meets the Step 2
  requirement that every sensor has its own stream with no aggregation.
- Names are lower case with underscores, no spaces, no leading slash.

Reserved for later (not yet defined, do not use for anything else):
`twin/<patient>/alert` for alerts sent elsewhere (the dashboard reads the alert from the
forecast).

Useful subscriptions: `hupa/#` (everything), `hupa/HUPA0004P/#` (one patient),
`hupa/+/glucose` (glucose of all patients), `twin/+/state` (all twin states).

### Signals and their cadence

Step 2 requires documenting whether each sensor is periodic or event-based.

| `signal` | Meaning | Unit | Type | Native cadence |
|---|---|---|---|---|
| `glucose` | Libre historic glucose | mg/dL | periodic | 15 min, but delayed (see `available_at`) |
| `glucose_scan` | Libre glucose from a manual scan | mg/dL | event | when the patient scans |
| `glucose_alt` | Second CGM (Medtronic sensor or Dexcom). Never merged with `glucose` | mg/dL | periodic | 5 min (median step in `data/inventory.txt` for both devices) |
| `fingerstick` | Strip / glucometer reading | mg/dL | event | when taken |
| `bolus` | Insulin bolus delivered | U | event | when delivered |
| `long_insulin` | Long-acting insulin dose | U | event | when logged |
| `carbs` | Carbohydrates eaten (non-zero entries only) | g | event | when logged |
| `basal_rate` | Basal rate now in force | U/h | event | on each rate change |
| `temp_basal` | Temporary basal, in percent of scheduled (100 = back to normal) | % | event | on start / end |
| `pump_suspend` | Pump stopped | none | event | when it happens |
| `pump_resume` | Pump restarted | none | event | when it happens |
| `note` | Free-text note | none | event | when written |
| `heart_rate` | Fitbit heart rate | bpm | periodic, irregular spacing | about 1-5 s |
| `steps` | Fitbit steps | steps/min | periodic | 1 min |
| `calories` | Fitbit energy | kcal/min | periodic | 1 min |
| `sleep` | Fitbit sleep stage segment | s (duration) | event | per segment |

### Which patient has which signal

This depends on the patient's devices (the loader chooses one source per signal per patient,
the pump if its file records the signal, otherwise Libre). A topic simply never receives
messages if the patient lacks that signal. Counts below come from `data/inventory.txt`.

| Group | Patients | What they publish |
|---|---|---|
| Medtronic pump | 0001, 0003, 0005, 0006, 0007, 0009, 0010, 0016 | `bolus` (square and dual boluses carry a duration in `detail`), `carbs`, `basal_rate`, `temp_basal`, `pump_suspend`, `pump_resume`, `fingerstick` (not 0010) |
| Roche pump | 0002, 0004, 0011, 0022, 0025 | `basal_rate`, `pump_suspend`, `pump_resume`, `fingerstick` (not 0025). `bolus` for all but 0011 (its file is glucometer only). `carbs` for all but 0025. `temp_basal` in practice only for 0004. `detail` of `bolus` is `null` for 0022 and 0025 (no bolus type recorded) |
| No pump (pens) | 0014, 0015, 0017-0021, 0023, 0024, 0026, 0027, 0028 | Libre only. `bolus` and `carbs` where the patient logged them (not 0015 or 0018), `long_insulin` for 0017, 0019-0021, 0023, 0024, 0026-0028. No `basal_rate` |
| All patients | all 25 | `heart_rate`, `steps`, `calories`, `sleep` |

Exceptions that matter for the demo:

- **HUPA0009P** has no glucose at all (its Libre file is empty), and **HUPA0010P** has only
  scans, so `glucose` receives no messages for them. Do not use them for glucose forecasting,
  and note that `replay.py --every glucose` would print nothing for them.
- **`glucose_alt`** exists only for HUPA0001P (Medtronic sensor) and HUPA0027P (Dexcom). The
  Dexcom data (2022-10 to 2023-01) comes after that patient's Libre and Fitbit data, so the
  loader's replay window will probably cut it. Check the loader output before relying on it.
- **`carbs` unit.** Libre exports carbs either in grams or in servings. The loader converts
  servings at 10 g each, so `carbs` messages are always grams.
- **HUPA0027P** covers hundreds of days and about 55% of all glucose readings. Always replay
  it with an explicit start and end, never in full.

## Message design

Payload is one JSON object per message, UTF-8. It is the event-table row from the loader,
plus `patient` and `seq`:

```json
{
  "patient": "HUPA0004P",
  "signal": "bolus",
  "seq": 1042,
  "timestamp": "2018-07-12T13:41:00",
  "available_at": "2018-07-12T13:41:00",
  "value": 3.3,
  "unit": "U",
  "source": "roche",
  "detail": "Std"
}
```

| Field | Meaning |
|---|---|
| `patient` | Patient ID. Repeats the topic so a message makes sense on its own (e.g. in a log) |
| `signal` | Same as the last topic level |
| `seq` | Counter per patient, starting at 1 for each replay run, in publish order. Lets a consumer detect lost or reordered messages |
| `timestamp` | When the measurement was made (device time) |
| `available_at` | When a live system would have received it. Equal to `timestamp` for every signal except `glucose` |
| `value` | Number, or `null` when there is none (`pump_suspend`, `pump_resume`, `note`) |
| `unit` | Unit string, or `null` |
| `source` | Device it came from: `libre`, `roche`, `medtronic`, `dexcom` or `fitbit` |
| `detail` | Extra text, or `null` |

Rules:

- **Timestamps** are ISO 8601 without a time zone (`2018-07-12T13:41:00`). The dataset has no
  time zone information, so these are the device's local clock times. Do not convert them.
- **Missing values are `null`**, because JSON has no NaN. A subscriber that feeds
  `PatientState.update` converts `null` to `float("nan")` for `value` and to `None` for `detail`.
- **`detail` must be passed through untouched.** `twin/state.py` reads the duration of square
  and dual boluses from it (e.g. `"Square over 0 days 01:00:00"`, matched by `over (.+)$`).
  For `sleep` it is `"<state> (<night|nap>)"`.
- **Time used for decay** is `timestamp`. **"Now"** for a snapshot is `available_at`. This is
  exactly how `replayer/replay.py` and `PatientState` already work.
- Consumers must not assume messages arrive in `timestamp` order. They arrive in `available_at`
  order, so a `glucose` reading can carry a `timestamp` hours older than the messages around it.

Example of a delayed glucose reading (measured at 13:30, received at the scan at 14:52):

```json
{"patient": "HUPA0004P", "signal": "glucose", "seq": 1180,
 "timestamp": "2018-07-12T13:30:00", "available_at": "2018-07-12T14:52:00",
 "value": 143.0, "unit": "mg/dL", "source": "libre", "detail": null}
```

## Publishing rules (replayer)

- **When a message is published.** A message is published at wall-clock time
  `t0 + (T - T0) / speed`, where `T` is the message's `available_at` (or `timestamp` with
  `--by timestamp`), `T0` is the start of the replayed period, `t0` is the wall-clock start and
  `speed` is the configurable multiplier. Delays are computed from `t0`, not accumulated
  sleeps, so drift does not build up. This is the Step 2 formula applied to the time at which
  a live system would see the reading. For all signals except `glucose`, `available_at`
  equals `timestamp`, so the formula holds literally for them.
- **Order.** Messages are published in `(available_at, timestamp)` order, the same order
  `replay()` uses today, and `seq` follows that order.
- **Skipped events.** Historic glucose with no `available_at` (never reached a live system)
  is not published. The replayer logs how many were skipped.
- **Publish everything.** All signals are published, not only those the twin uses, so the
  dashboard and ML can use heart rate, steps and so on.
- **QoS 1, not retained.** QoS 1 so readings are not silently dropped, with `seq` to verify.
  Sensor messages are not retained, because a retained reading would be delivered to a late
  subscriber as if it were current. If throughput is a bottleneck at high speed (heart rate is
  about one message per second per patient, so 3600x means thousands per second), measure
  QoS 0 against QoS 1 and record the result in the report.
- **Several patients** can be replayed at once, since the patient is part of the topic.
- **Pause, resume and stop.** The replayer subscribes to `replay/<patient>/control` and accepts
  `{"command": "pause"}`, `{"command": "resume"}` and `{"command": "stop"}` (QoS 1, not
  retained, so an old command is never applied to a later run). While paused nothing is
  published, and the twin, which only reacts to readings, pauses with it. On resume the schedule
  shifts by the time spent paused: the replay continues where it stopped rather than publishing
  the missed messages at once. Stop ends the replay early.
- **Replay status.** `replay/<patient>/status` (retained) is
  `{"patient": ..., "state": ..., "speed": ...}` with state `starting` (set by the launcher),
  `playing`, `paused`, `finished`, or `stopped` (by the stop command, or the broker's last will
  if the replayer dies without finishing).

## Starting replays: the launcher (`replayer/launcher.py`)

The dashboard has no backend, so it cannot start a process itself. The launcher is a small
always-on service that does it for it:

- On start it publishes, retained, `replay/patients`: a JSON list of
  `{"patient": "HUPA0007P", "trained_until": "2018-09-28T23:34:54"}`, one per event table.
  `trained_until` (from `ml/models/<patient>.json`, `null` without a model) lets the dashboard
  start a replay where the model has not seen the data. Its last will clears this message, so
  an empty `replay/patients` means the launcher is gone.
- It subscribes to `replay/start` and accepts
  `{"patient": ..., "speed": 3600, "start": "...", "end": "..."}` (all but `patient` optional,
  the same as the replayer's `--speed`, `--start` and `--end`; QoS 1, not retained). It runs the
  replayer for that patient as a child process and sets the status to `starting` until the
  replayer reports `playing`.
- It refuses unknown patients, invalid values, and patients that are already replaying
  (`playing` or `paused` on their status topic, so also replays started from a terminal). The
  reason is in `docker compose logs launcher`.
- The broker has no authentication, so anyone who can reach it can start replays. Fine for a
  local demo only.

## Twin output: `twin/<patient>/state`

Published by the twin after each `glucose`, `glucose_scan` and `steps` message under Docker
(`SNAPSHOT_ON` in `docker-compose.yml`). `steps` arrives every minute of data, so the state keeps
updating between glucose readings; `glucose` is null until the first one arrives. Run outside
Docker, the default is `glucose` only (the same as `--every glucose` in `replay.py`). The payload
is the dict returned by `PatientState.snapshot()`, with `time` in the same ISO format and `null`
for missing values:

```json
{"time": "2018-07-12T14:52:00", "glucose": 143.0, "glucose_age_min": 82.0,
 "iob": 2.41, "iob_bolus": 1.65, "iob_basal": 0.76, "iob_long": 0.0,
 "cob": 18.5, "basal_rate": 0.85, "suspended": false, "temp_basal": null}
```

State messages **are retained**, so a dashboard that connects late immediately gets the
latest state.

## Twin output: `twin/<patient>/forecast`

Published by the twin right after each state message, **retained**, for patients with a trained
model (`ml/models/<patient>.json`, written by `python3 -m ml.train`; the twin loads them at
start). The model is the age-aware shrinkage of `ml/model.py`. A real HUPA0004P message,
shortened to two of the eight levels and one horizon, numbers rounded:

```json
{"patient": "HUPA0004P", "time": "2018-07-18T02:22:00", "model": "shrink-v1",
 "trained_until": "2018-07-17T09:13:18", "in_training_period": false,
 "last": 393.0, "glucose_age_min": 416.0,
 "levels": [0.05, 0.1], "default_level": 0.05, "alert": true,
 "forecasts": [{"horizon": 30, "time": "2018-07-18T02:52:00", "value": 168.3,
                "low": {"0.05": 52.5, "0.1": 56.2}, "high": {"0.05": 278.8, "0.1": 248.0},
                "alert": true}],
 "level_stats": {"0.05": {"30": {"lows": 79, "alerts": 528, "caught": 75, "forecasts": 682,
                                  "recall": 0.949, "precision": 0.142, "flagged": 0.774}}}}
```

- `last`, `glucose_age_min`: the latest known glucose and its age, the same as in the state.
- `levels`: the lower-tail levels the model offers. At level L the range runs from `low[L]`
  to `high[L]`, the L and 1 - L quantiles of the model's training errors for readings this old
  (level 0.05 = a 90% band). Keys are the level as text.
- A **low alert** at level L means `low[L] < 70`: roughly, at least an L chance of a low.
  `alert` (per horizon and overall) is at `default_level`; a consumer may pick another level.
- `level_stats`: what each level achieved on this patient's training period, per horizon
  (`recall` = share of lows caught, `precision` = share of alerts that were real lows,
  `flagged` = share of forecasts with an alert). `null` when there was nothing to count.
- `in_training_period`: the model has seen this time. Replay from `trained_until` for a fair test.

### How the twin service behaves (`twin/service.py`)

- It subscribes to `hupa/+/#` and keeps one `PatientState` per patient.
- **Start it before the replayer.** Sensor messages are not retained, so anything published
  while the twin is not subscribed is lost.
- **`seq == 1` starts a new replay run** and resets that patient's state. Any other `seq`
  that does not follow the previous one is logged as a gap (a lost or reordered message).
- It publishes the state after each message whose signal is in `--on` or `SNAPSHOT_ON`:
  `glucose,glucose_scan,steps` in `docker-compose.yml`, `glucose` if neither is set.
- It only reads the broker. It never reads the event files, so the replayer can be swapped
  for any other publisher that follows this contract.

## Alternatives considered

| Alternative | Why not |
|---|---|
| One topic per patient, signal inside the payload | Breaks the "each sensor has its own topic" requirement, and consumers could not subscribe to a single signal |
| Topic per device (`libre`, `roche`, `fitbit`) | A pump produces several unrelated signals, and the assignment asks for one topic per sensor |
| Source in the topic (`hupa/<patient>/<source>/<signal>`) | The loader picks the source per patient, so topic names would differ between patients and wildcard subscriptions would break. `source` stays in the payload |
| Batch several readings in one message | Not allowed: each reading is its own message |
| Binary formats (Protobuf, Avro) | JSON can be read directly with `mosquitto_sub`, which helps debugging, and the message volume is small enough |
| Merge raw and derived data in one namespace | `hupa/` is raw input and `twin/` is derived output, so a consumer can tell at a glance what it is reading |

## Dashboard (`dashboard/index.html`)

Browsers cannot open raw MQTT over TCP, so the broker also listens for **MQTT over WebSockets
on port 9001**. The page subscribes to `twin/+/state` (to list patients and get the retained
latest state), `twin/+/forecast` (forecast line, band and low alerts, at the level the user
picks on a slider; default `default_level`) and to `hupa/<patient>/<signal>` for `glucose`, `glucose_scan`, `bolus`, `carbs`
and `steps`. It does not subscribe to `heart_rate` (about 3600 messages per second at 3600x).
A `seq` lower than the previous one starts a new replay run and clears the trace. It also
subscribes to `replay/+/status` and `replay/patients`: its "Start a replay" box publishes to
`replay/start`, and while a replay is playing or paused, its pause/resume and stop buttons
publish to `replay/<patient>/control`.

The glucose trace grows in batches, not one reading at a time: Libre historic readings reach a
live system only when the patient scans (`available_at`), and each scan delivers up to 8 h of
readings at once. That is what a live system would see, not a fault. `--by timestamp` replays
them as measured instead, which looks smoother but shows data the twin could not have had yet.

## Quick check

```
docker compose exec broker mosquitto_sub -t 'hupa/#' -v
docker compose exec broker mosquitto_sub -t 'twin/+/state' -v
docker compose exec broker mosquitto_sub -t 'twin/+/forecast' -v
docker compose exec broker mosquitto_sub -t 'replay/#' -v
docker compose exec broker mosquitto_pub -t 'replay/HUPA0004P/control' -m '{"command": "pause"}'
docker compose exec broker mosquitto_pub -t 'replay/start' -m '{"patient": "HUPA0004P", "speed": 3600}'
```