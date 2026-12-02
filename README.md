# digitalTwin

A digital shadow of glucose in type 1 diabetes, built on the HUPA-UCM dataset.
UvA Digital Twin Engineering, Group 11, P2 2026.

## What this is

Real CGM, insulin-pump and Fitbit recordings are replayed as if they were arriving live. A
twin listens to the readings and keeps a state for each patient: latest glucose, insulin on
board and carbs on board. The goal is to forecast glucose 30-60 minutes ahead and flag lows
(< 70 mg/dL) and highs (> 180 mg/dL) before they happen: a warning for the patient and a
review for the clinician. The twin only observes and predicts. It never feeds back to the pump.

Data: HUPA-UCM, 25 free-living patients, about two weeks each (Hidalgo et al., 2024,
*Data in Brief* 55, 110559, https://doi.org/10.1016/j.dib.2024.110559). Download:
https://data.mendeley.com/datasets/3hbcscwz44/1. Put it in `data/raw/` if it is not there.
See [`data/README.md`](data/README.md) for the file formats and the event table.

## How it works

```mermaid
flowchart LR
    raw[data/raw] -->|notebooks/loader.py| ev[data/processed/events]
    ev -->|replayer/publisher.py| mq((Mosquitto broker))
    mq -->|hupa/patient/signal| tw[twin/service.py]
    tw -->|twin/patient/state| mq
    mq -->|WebSockets| dash[dashboard]
    mq -.->|planned| ml[ML forecast]
```

- **No interpolation.** Every sensor is replayed at its own native cadence (Libre glucose every
  15 min, heart rate irregular, insulin and meals as events), as the course feedback required.
- **`available_at`.** Each event has the time it was measured (`timestamp`) and the time a live
  system would have received it (`available_at`). They differ for Libre historic glucose, which
  only reaches the app when the patient scans the sensor. The replay follows `available_at`.
- **One topic per sensor per patient, one message per reading**, over MQTT (Mosquitto). The
  replayer and the twin only talk through the broker. The topics and the message format are
  defined in [`broker/README.md`](broker/README.md). Read it before changing either side.
- **Patient state** (`twin/state.py`) is built from the messages only. See "The twin state" below.

## Project structure

```text
digitalTwin/
├── README.md
├── docker-compose.yml         # broker, twin, replayer (the replayer runs on demand)
├── requirements.txt
├── .dockerignore
├── .gitignore
├── data/
│   ├── README.md              # guide to the raw files and the event table
│   ├── inventory.txt          # output of notebooks/inventory.py
│   ├── raw/                   # untouched files from Mendeley
│   ├── mendeley_processed/    # untouched processed files from Mendeley
│   └── processed/events/      # one CSV per patient, made by the loader (git-ignored)
├── notebooks/                 # loader and per-device parsers, data discovery
│   ├── loader.py              # raw files -> event table per patient
│   ├── libre.py  medtronic.py  roche.py  dexcom.py  fitbit.py
│   └── inventory.py
├── broker/
│   ├── README.md              # topics, message format, publishing rules
│   └── mosquitto.conf
├── replayer/
│   ├── replay.py              # in-process replay (no broker), also used by the tests
│   ├── publisher.py           # replay to the broker
│   ├── test_publisher.py
│   └── Dockerfile
├── twin/
│   ├── state.py               # patient state: insulin and carbs on board
│   ├── service.py             # subscribes to the broker, publishes the state and forecast
│   ├── test_state.py
│   ├── test_service.py
│   └── Dockerfile
├── ml/
│   ├── train.py               # fit the per-patient forecast model -> ml/models/ (git-ignored)
│   ├── model.py               # the model the twin runs: forecast, range, low alert
│   ├── alerts.py              # low-alert evaluation and level sweep on the test period
│   ├── evaluate.py, baselines.py  # twin forecast against baselines
├── dashboard/                 # one-page live dashboard (index.html)
└── report/
```

## Quick start (Docker)

You need Docker Desktop running, and Python 3.10+ for the one-off data step. Run everything
from the repo root.

**1. Build the event tables (once, about 2.5 minutes).** They are git-ignored, so a fresh clone
does not have them.

```bash
pip install -r requirements.txt
python notebooks/loader.py
```

Then train the forecast models (about a minute; also git-ignored). Without them the twin still
runs, but publishes no forecast.

```bash
python3 -m ml.train
```

**2. Start the broker, the twin and the dashboard.**

```bash
docker compose up -d --build broker twin dashboard
```

Open http://localhost:8080 (add `?patient=HUPA0004P` to pick a patient; otherwise it follows
the first one the twin reports). The forecast card's slider sets the band width and with it the
low-alert sensitivity; below it, the page shows what that setting achieved on the patient's
training data. Keep it open before the replay starts: raw readings are not
retained, so the glucose trace only shows what arrived while the page was open.

**3. Watch what the twin publishes** (in a second terminal).

```bash
docker compose exec broker mosquitto_sub -t 'twin/+/state' -v
```

**4. Replay a patient** (in a third terminal). Start the twin first (step 2): sensor messages
are not retained, so anything sent while the twin is not listening is lost.

```bash
docker compose run --rm replayer HUPA0004P --speed 3600
```

`--speed 3600` is one hour of data per second. The dashboard and the terminal from step 3
update as the messages arrive. The Pause button above the chart pauses the replay itself (and so
the twin); Resume continues where it stopped. Drag the chart sideways to look back at what the page
has received: it then shows the forecast made at that moment and what happened after; Live returns. Glucose appears in batches, one per sensor scan,
because that is when a live system receives Libre readings (see `available_at` above). To watch the raw readings instead: `mosquitto_sub -t 'hupa/#' -v`.
For forecasts on data the model has not seen, start the replay at the patient's
`trained_until` (printed by `ml.train`, also in `ml/models/<patient>.json`), e.g.
`docker compose run --rm replayer HUPA0004P --start 2018-07-17T09:14 --speed 3600`.
For a short demo, replay part of a patient, e.g.
`docker compose run --rm replayer HUPA0007P --start 2018-09-24T00:00 --end 2018-09-25T13:00 --speed 3600`
(about 40 s; open `?patient=HUPA0007P`).

**5. Stop everything:** `docker compose down`.

If `docker compose up` fails with `port is already allocated` or `address already in use`,
something else uses port 1883, 9001 or 8080, often a local `mosquitto` or
`python -m http.server` started outside Docker. Stop it (`lsof -i :1883` shows which process).

### Replayer options

Anything after the patient ID is passed to `replayer/publisher.py`:

| Option | Meaning |
|---|---|
| `--speed N` | Time scale: 3600 = one hour per second, 1 = real time. Omit to publish as fast as possible |
| `--start`, `--end` | Replay window, e.g. `--start 2018-07-10T00:00 --end 2018-07-12T00:00` |
| `--signals a,b` | Publish only these signals (e.g. leave out `heart_rate` to cut the message rate) |
| `--by timestamp` | Schedule by measurement time instead of `available_at` |
| `--qos 0\|1` | MQTT delivery level (default 1) |
| `--limit N` | Stop after N messages (smoke test) |
| `--host`, `--port` | Broker address (env `MQTT_HOST`, `MQTT_PORT`; default `localhost:1883`) |

At the end it prints how late each message was published, as evidence that the cadence was
kept. A warning appears if the replay cannot keep up at the chosen speed.

### Running without Docker

The broker must still be running (`docker compose up -d broker`).

```bash
python -m twin.service                                  # the twin
(cd dashboard && python3 -m http.server 8080)           # the dashboard, http://localhost:8080
python -m replayer.publisher HUPA0004P --speed 3600     # the replayer
python -m replayer.replay HUPA0004P --speed 3600        # in-process replay, no broker
python -m pytest twin replayer                          # tests
```

`replayer.replay` skips the broker and feeds the state directly. It prints the same state at
every glucose reading, which makes it the reference for checking the broker path.

### If nothing happens

- `FileNotFoundError ... events/HUPA0004P.csv`: the loader has not run (step 1).
- `Cannot reach the broker` or a Docker socket error: Docker Desktop is not running.
- Replay runs but no state appears: the twin was not running before the replay started. Check
  `docker compose logs twin`.
- State appears but the first values look odd: the first ~5 hours of a replay are a warm-up.

## Reading the twin output

`twin/<patient>/state` is published after each glucose message. It is retained, so a late
subscriber immediately gets the latest state. Fields: `time`, `glucose`, `glucose_age_min`,
`iob` (split into `iob_bolus`, `iob_basal`, `iob_long`), `cob`, `basal_rate`, `suspended`,
`temp_basal`.

Libre historic glucose arrives late and in batches: when the patient scans, the last hours of
readings arrive together. The twin then publishes several snapshots with the same `time`, the
oldest reading first, and `glucose_age_min` shrinking from one to the next. This is expected and
shows how stale the information a live system has really is.

## The twin state

The state (`twin/state.py`) models every dose with the two-compartment absorption curve
of Hovorka et al. (2004): the fraction still on board t minutes after a dose is
`(1 + t/tau) * exp(-t/tau)`, with `tau` = 55 min for insulin and 40 min for carbs by default
(`twin.state.Params`). Basal, square/dual boluses and long-acting insulin (modelled as flat over
24 h) are integrated in closed form. Pumps log the delivered basal rate, so temp basals are
already in `basal_rate`; suspensions deliver nothing until resumed. The first ~5 h of a replay
are a warm-up: insulin given before the window is unknown.

Validation: for 6 of the 8 Medtronic patients, the bolus insulin on board correlates
0.97-0.99 with the pump's own `BWZ Active Insulin` at its best `tau` (40-55 min). HUPA0003P,
0005P and 0010P correlate only 0.5-0.75 (unexplained; 0003P uses mostly dual/square boluses).
The pump's estimate depends on its active-insulin-time setting, so this checks the
bookkeeping, not the physiology: fit `tau` per patient on glucose forecast error.

The broker hop does not change the result: `twin/test_service.py` feeds the same events
through messages and through the in-process replay and checks the snapshots are identical.

## Status against the assignment

| Step | Status |
|---|---|
| 1. Dataset | Done, approved. Described in `data/README.md` |
| 2. Historical replay | Done. Per-signal topics on Mosquitto, configurable speed, timing reported. Periodic or event-based documented per signal in `broker/README.md` |
| 3. Representation model | State model implemented and fed only from the broker. Still to write for the report: the entities, relations and transitions, and the alternatives considered. A replay starts from an empty state (warm-up) |
| 4. Machine learning | Per-patient age-aware shrinkage forecast with an error range and low alert (`ml/`), evaluated on each patient's last 30% against baselines (`ml.evaluate`, `ml.baselines`, `ml.alerts`). Runs inside the twin |
| 5. Visualisation | Live dashboard (`dashboard/index.html`): latest glucose and its age, insulin and carbs on board, pump state, a 12 h trace with boluses and meals, and time in range, and the +30/+60 min forecast with its band and low alerts at a user-chosen level. Fed only from the broker |
| 6. Docker | Broker, twin and replayer run in containers. The event tables must be built first (see Quick start). Dashboard served by nginx. ML to be added |
| Report | Fidelity evidence so far: the pump comparison and the broker-equals-in-process test. Drift, limitations and division of work still to write |

## Next steps

1. **Low alerts are noisy.** At the default level about half of all forecasts are flagged and
   only ~1 in 8 alerts is a real low (`python3 -m ml.alerts`), because the latest known glucose
   is often hours old. Decide the default with the team; fresher glucose (scans) helps most.
2. **Pick the patient set.** Use the loader's per-patient flags. HUPA0009P has no glucose and
   HUPA0010P only scans: exclude them from glucose forecasting. HUPA0011P (no insulin), 0015P
   and 0018-0021P (no rapid insulin or carbs) can be used for glucose-only baselines, but not
   for models that need meals or insulin.
3. **Fit `tau_insulin` and `tau_carbs` per patient** on the training period, by forecast error
   (a grid of e.g. 30-90 min for insulin and 20-60 min for carbs is enough).
4. **Add the glucose effect** on top of the state: the Medtronic Bolus Wizard columns give each
   patient's insulin sensitivity and carb ratio, a starting point for the twin's parameters.
5. **Packaging**: decide how other people get the event tables (build them in a container on
   first start, or ship a small demo subset).
6. **Timing evidence for the report**: run a long replay at a few speeds with QoS 1 and QoS 0
   and keep the lateness summary. Heart rate is the busiest signal.
7. **Finish the data clean-up** listed as "not handled yet" in `data/README.md`: device clock
   changes, daylight-saving switches, clock alignment between devices, and Fitbit non-wear.
8. Look into the 3 Medtronic patients whose insulin on board does not match the pump's estimate.

## ML forecasting: what to pay attention to

- **Only use what was available at forecast time.** A feature at time `t` may only use events
  with `available_at <= t`, not `timestamp <= t`. Libre historic glucose arrives a median of
  1-2.5 h late, so the latest known glucose is usually about an hour old. Using `timestamp`
  leaks the future and makes results look far better than a live system could achieve.
  State your forecast horizon from `t`, not from the last reading.
- **Do not interpolate targets or inputs** (course requirement). Evaluate only at times where a
  real reading exists. Libre historic glucose is every 15 min, so a 30-min forecast is 2 steps,
  not 6 on a 5-min grid. Keep `glucose_scan` and `glucose_alt` (other sensors) apart from
  `glucose`: they measure differently.
- **Split by time, never shuffle.** Readings minutes apart are nearly identical, so a random
  split puts near-copies of test points in training. Train on each patient's earlier days and
  test on the later ones. Also try leave-one-patient-out to see if a model generalises. Fit
  `tau` and any scaling on training data only.
- **Drop the warm-up**: the first ~5 h of each window, where insulin on board is unknown.
- **Missing is not zero.** No carbs or bolus logged does not mean none were eaten or given;
  several patients log none at all. No steps can mean the watch was off, not rest (check for
  heart-rate gaps).
- **Balance patients.** HUPA0027P has 576 days and 55% of all glucose readings; most others have
  about 14 days. Weight or cap per patient, and report per-patient results, so one patient does
  not dominate the score.
- **Patients differ by therapy**: Medtronic pump, Roche pump, or pens (long-acting insulin, no
  basal). Report results per group, or include the therapy as a feature.
- **Compare against simple baselines**: "glucose stays at the last value" and a linear trend of
  the last readings. Report MAE/RMSE in mg/dL, and also how well lows (< 70 mg/dL) are caught,
  since those matter most clinically.

## Documentation

- [`data/README.md`](data/README.md): raw file formats and the replay event table
- [`broker/README.md`](broker/README.md): topics, message format, publishing rules, twin behaviour