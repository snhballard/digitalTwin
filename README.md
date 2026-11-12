# digitalTwin

Repository for the UvA Digital Twin project, Group 11, P2 2026.

# Project Structure

```text
digital-twin-t1d/
├── README.md
├── docker-compose.yml
├── data/
│   ├── raw/                  # untouched files from Mendeley
│   ├── mendeley_processed/   # untouched processed files from Mendeley
│   └── processed/            # data we process ourselves
├── replayer/
├── twin/
├── notebooks                 # helper scripts for data discovery
├── ml/
├── dashboard/
└── report/
```

# Running

Needs Python 3.10+ (tested with 3.10 + pandas 2.3 and 3.13 + pandas 3). Run from the repo root.

```bash
pip install -r requirements.txt
```

Without a ready Python environment, use `uv` instead: prefix each command below with
`uv run --no-project --with-requirements requirements.txt`.

```bash
python notebooks/loader.py
```

Builds one event table per patient from `data/raw/` into `data/processed/events/`
(git-ignored, ~1.6 GB). Takes about 2.5 minutes and prints one summary per patient as it
goes (HUPA0027P, near the end, is the slowest). See the "Replay event table" section of `data/README.md`.

```bash
python -m replayer.replay HUPA0001P --speed 3600
```

Replays a patient as if live (events in `available_at` order; `--speed 3600` = one hour per
second; leave it out to run as fast as possible) and prints the patient state at every glucose
reading: latest glucose and its age, insulin on board (bolus, basal, long-acting), carbs on
board, and the basal rate.

The state (`twin/state.py`) models every dose with the two-compartment absorption curve
of Hovorka et al. (2004): the fraction still on board t minutes after a dose is
`(1 + t/tau) * exp(-t/tau)`, with `tau` = 55 min for insulin and 40 min for carbs by default
(`twin.state.Params`). Basal, square/dual boluses and long-acting insulin (modelled as flat over
24 h) are integrated in closed form. Pumps log the delivered basal rate, so temp basals are
already in `basal_rate`; suspensions deliver nothing until resumed. The first ~5 h of a replay
are a warm-up: insulin given before the window is unknown.

```bash
python -m pytest twin
```

Validation: for 6 of the 8 Medtronic patients, the bolus insulin on board correlates
0.97-0.99 with the pump's own `BWZ Active Insulin` at its best `tau` (40-55 min). HUPA0003P,
0005P and 0010P correlate only 0.5-0.75 (unexplained; 0003P uses mostly dual/square boluses).
The pump's estimate depends on its active-insulin-time setting, so this checks the
bookkeeping, not the physiology: fit `tau` per patient on glucose forecast error.

# Next steps

1. **Pick the patient set.** Use the loader's per-patient flags. HUPA0009P has no glucose and
   HUPA0010P only scans: exclude them from glucose forecasting. HUPA0011P (no insulin), 0015P
   and 0018-0021P (no rapid insulin or carbs) can be used for glucose-only baselines, but not
   for models that need meals or insulin.
2. **Fit `tau_insulin` and `tau_carbs` per patient** on the training period, by forecast error
   (a grid of e.g. 30-90 min for insulin and 20-60 min for carbs is enough).
3. **Add the glucose effect** on top of the state: the Medtronic Bolus Wizard columns give each
   patient's insulin sensitivity and carb ratio, a starting point for the twin's parameters.
4. **Finish the data clean-up** listed as "not handled yet" in `data/README.md`: device clock
   changes, daylight-saving switches, clock alignment between devices, and Fitbit non-wear.
5. Look into the 3 Medtronic patients whose insulin on board does not match the pump's estimate.
6. Build the dashboard on `replayer.replay.run(...)`, which yields a state snapshot per reading.

# ML forecasting: what to pay attention to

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
