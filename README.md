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
    ev --> rep[replayer]
    rep -->|hupa/patient/signal| mq((Mosquitto broker))
    mq -->|hupa/patient/signal| tw[twin + forecast]
    tw -->|twin/patient/state, forecast| mq
    mq -->|WebSockets| dash[dashboard]
    dash -->|replay/start, replay/patient/control| mq
    mq -->|replay/start| la[launcher]
    la -->|starts| rep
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

**1. Start everything:** the broker, the twin, the dashboard and the launcher, which starts
replays for the dashboard.

```bash
docker compose up -d --build
```

If you built the event tables or trained the models after this, restart the twin and the
launcher: `docker compose restart twin launcher`.

**2. Open the dashboard:** http://localhost:8080

**3. Stream a patient.** In the "Start a replay" box, pick HUPA0002P, keep "from where the
model's training data ends" and "1 h per second", and click **▶ Start**. The dashboard switches
to that patient and fills up as the readings arrive.

This replays HUPA0002P's last four days (23 to 27 June 2018) at one hour of data per second, so
a bit under 2 minutes. Starting where the training data ends means the forecasts are on data the
model has not seen. The first ~5 hours are a warm-up (insulin given before the window is
unknown). HUPA0002P is the patient where the low alert helps most, with no gaps in the glucose
trace: 5 of its 8 lows were flagged in advance, a median of 27 minutes ahead. The best ones are
on 26 June: the lows at 07:28, 12:29 (down to 40 mg/dL, flagged 57 minutes ahead) and 18:01
were all flagged. The low at 11:51 on 25 June was missed. For a slower demo pick "30 min per
second".

The tiles show the latest glucose (and how old it is), insulin and carbs on board, the pump and
the +30/+60 min forecast. The chart shows the last 12 hours: glucose, sensor scans (○),
boluses (▲), meals (●), the dashed forecast with its band, and a red mark at the top wherever
a low alert was raised. The "Low alert sensitivity" slider widens or narrows the band: wider
means more alerts, and the note below it says how that setting did on the training data.

**4. Pause, resume and stop.** Click **⏸ Pause** above the chart. It pauses the replayer itself,
so the twin stops too. Click **▶ Resume** to continue exactly where it stopped, or **■ Stop** to
end the replay. You can then start it again from the top.

**5. Look back in time.** Drag the chart to the right to move back (this works while playing,
paused or after the replay ends). The dashed vertical line is the moment you selected. The chart
shows the forecast the twin made at that moment and what really happened after it, so you can
drag to a red low-alert mark and see whether the low came. Click **Live** to jump back to the
latest data. You can only look back over data the page received while it was open, so don't
reload it during the demo.

**6. Stop everything:**

```bash
docker compose down
```

### Replaying from a terminal

For options the dashboard does not offer, such as a custom window, run the replayer yourself
with the dashboard already open. Pause, resume and stop on the dashboard work for it too.

```bash
docker compose run --rm replayer HUPA0002P --start 2018-06-23T00:16 --speed 3600
```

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
- **`FileNotFoundError ... events/HUPA0002P.csv`**: run the loader (Setup).
- **Dashboard shows no forecast** ("no model"): train the models, then `docker compose restart twin`.
- **"No launcher running"** in the Start box: `docker compose up -d launcher`. If it starts but
  lists no patients, build the event tables first (Setup) and restart it.
- **Start does nothing**: see `docker compose logs launcher` for why it refused.
- **Replay runs but the dashboard stays empty**: the twin was not running when the replay
  started. Check `docker compose logs twin`, then stop and start the replay again.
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
