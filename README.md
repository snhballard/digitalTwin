# digitalTwin

A digital shadow of glucose in type 1 diabetes, built on the HUPA-UCM dataset.
UvA Digital Twin Engineering, Group 11, P2 2026.

Real CGM, insulin-pump and Fitbit recordings are replayed as if they were arriving live. A twin
listens to the readings, keeps a state per patient (latest glucose, insulin and carbs on board),
forecasts glucose 30 and 60 minutes ahead and raises low alerts (< 70 mg/dL). A dashboard shows
it all live. The twin only observes and predicts; it never feeds back to the pump.

```mermaid
flowchart LR
    raw[data/raw] -->|notebooks/loader.py| ev[data/processed/events]
    ev -->|replayer| mq((Mosquitto broker))
    mq -->|hupa/patient/signal| tw[twin + forecast]
    tw -->|twin/patient/state, forecast| mq
    mq -->|WebSockets| dash[dashboard]
    dash -->|replay/patient/control| mq
```

Every sensor is replayed at its own native cadence, with no interpolation. Libre glucose is
replayed when a live system would have received it (`available_at`, the next sensor scan), so
it arrives in batches.

Data: HUPA-UCM, 25 patients, about two weeks each (Hidalgo et al., 2024, *Data in Brief* 55,
110559, https://doi.org/10.1016/j.dib.2024.110559), from
https://data.mendeley.com/datasets/3hbcscwz44/1, in `data/raw/`.

## Setup (once)

You need Docker Desktop running and Python 3.10+. Run everything from the repo root.

```bash
pip install -r requirements.txt
```

Build the event tables (about 2.5 min) and train the forecast models (about 1 min). Both are
git-ignored, so a fresh clone has neither. Without the models the twin runs but shows no
forecast.

```bash
python notebooks/loader.py
```

```bash
python3 -m ml.train
```

## Demoing the dashboard

**1. Start the broker, the twin and the dashboard.**

```bash
docker compose up -d --build broker twin dashboard
```

If you trained the models after the twin was already running, restart it with
`docker compose restart twin`.

**2. Open the dashboard before you start the replay:**
http://localhost:8080/?patient=HUPA0007P

The page only keeps the readings that arrive while it is open, so open it first and do not
reload it during the demo.

**3. Stream a patient** (in a terminal):

```bash
docker compose run --rm replayer HUPA0007P --start 2018-09-28T23:35 --speed 3600
```

This replays HUPA0007P's last four days at one hour of data per second, so about 1.5 minutes.
It starts where the model's training data ends, so the forecasts are on data the model has not
seen. The first ~5 hours are a warm-up (insulin given before the window is unknown). Lows happen
on 1 and 2 October, in the second half of the replay. For a slower demo use `--speed 1800`.

The tiles show the latest glucose (and how old it is), insulin and carbs on board, the pump and
the +30/+60 min forecast. The chart shows the last 12 hours: glucose, sensor scans (○),
boluses (▲), meals (●), the dashed forecast with its band, and a red mark at the top wherever
a low alert was raised. The "Low alert sensitivity" slider widens or narrows the band: wider
means more alerts, and the note below it says how that setting did on the training data.

**4. Pause and resume.** Click **⏸ Pause** above the chart. It pauses the replayer itself, so
the twin stops too. Click **▶ Resume** to continue exactly where it stopped. The button reads
"No replay running" before the replay starts and after it ends.

**5. Look back in time.** Drag the chart to the right to move back (this works while playing,
paused or after the replay ends). The dashed vertical line is the moment you selected. The chart
shows the forecast the twin made at that moment and what really happened after it, so you can
drag to a red low-alert mark and see whether the low came. Click **Live** to jump back to the
latest data. You can only look back over data the page received while it was open.

**6. Stop everything:**

```bash
docker compose down
```

To demo another patient, change `?patient=` (or use the selector in the header) and replay that
patient. To start a replay at a patient's unseen data, use their `trained_until` from
`ml/models/<patient>.json` as `--start`. Otherwise the dashboard warns that the forecasts are
on training data.

### Replayer options

Anything after the patient ID is passed to `replayer/publisher.py`:

| Option | Meaning |
|---|---|
| `--speed N` | 3600 = one hour of data per second, 1 = real time. Omit to publish as fast as possible |
| `--start`, `--end` | Replay window, e.g. `--start 2018-07-10T00:00 --end 2018-07-12T00:00` |
| `--signals a,b` | Publish only these signals |
| `--by timestamp` | Schedule by measurement time instead of `available_at` |

At the end the replayer prints how late each message was published.

### If something does not work

- **Port already allocated** on `docker compose up`: something else uses port 1883, 9001 or
  8080, often a local `mosquitto` or `python -m http.server`. Stop it (`lsof -i :1883`).
- **`FileNotFoundError ... events/HUPA0007P.csv`**: run the loader (Setup).
- **Dashboard shows no forecast** ("no model"): train the models, then `docker compose restart twin`.
- **Replay runs but the dashboard stays empty**: the twin or the page was not open when the
  replay started. Check `docker compose logs twin`, reload the page and replay again.
- **Watch the raw messages**:
  `docker compose exec broker mosquitto_sub -t 'twin/+/state' -v` (or `-t 'hupa/#'` for the sensors).

## Development

```bash
python -m pytest twin replayer ml        # tests
python -m replayer.replay HUPA0004P      # in-process replay without the broker
```

## Documentation

- [`data/README.md`](data/README.md): raw file formats and the replay event table
- [`broker/README.md`](broker/README.md): topics, message formats, twin output, dashboard
