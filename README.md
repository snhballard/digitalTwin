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
python -m ml.evaluate
```

Forecasts glucose 30 and 60 min ahead for the 6 Medtronic patients with Bolus Wizard settings
and historic glucose (0001, 0003, 0005, 0006, 0007, 0016) and compares the twin with simple
baselines. Takes about 35 s. See "Glucose forecast" below.

```bash
python -m pytest twin
```

Validation: for 6 of the 8 Medtronic patients, the bolus insulin on board correlates
0.97-0.99 with the pump's own `BWZ Active Insulin` at its best `tau` (40-55 min). HUPA0003P,
0005P and 0010P correlate only 0.5-0.75 (unexplained; 0003P uses mostly dual/square boluses).
The pump's estimate depends on its active-insulin-time setting, so this checks the
bookkeeping, not the physiology: fit `tau` per patient on glucose forecast error.

# Glucose forecast

`twin/forecast.py` predicts glucose from the twin state: the latest known glucose, minus the
bolus insulin absorbed between that reading and the target time times the insulin
sensitivity (ISF), plus the carbs absorbed in that span times ISF / carb ratio. ISF and the carb
ratio are the Medtronic Bolus Wizard settings (`isf` and `carb_ratio` events), as a median per
hour of day from the training period. Only doses and meals known at the forecast time count;
basal and long-acting insulin are assumed to balance the body's own glucose production.

`ml/evaluate.py` makes a forecast at `t = T - h` for every real historic reading at `T`, from
events with `available_at <= t` only. Each patient is split by time: the first 70% of days fit
`tau_insulin` (30-90 min) and `tau_carbs` (20-60 min) by MAE, and the rest is the test set.
The first 5 h are dropped. Output goes to `data/processed/forecast/` (per-forecast CSVs,
`metrics.csv`, `fitted.csv`).

Test results (mean over the 6 patients, each weighs the same; 137 test readings below 70):

| Horizon | Model | MAE (mg/dL) | RMSE | Lows caught | Low alarms correct |
|---|---|---|---|---|---|
| 30 min | last value | 75.5 | 94.1 | 17% | 19% |
| | linear trend (30 min) | 88.2 | 114.6 | 58% | 15% |
| | twin, Hovorka taus (55/40) | 72.4 | 94.1 | 25% | 15% |
| | twin, fitted taus | **69.4** | **87.9** | 14% | 13% |
| 60 min | last value | 81.2 | 99.4 | 12% | 14% |
| | linear trend (30 min) | 99.1 | 124.6 | 55% | 13% |
| | twin, Hovorka taus (55/40) | 78.5 | 100.8 | 17% | 13% |
| | twin, fitted taus | **74.8** | **94.2** | 7% | 12% |

What this shows:
- **The upload lag dominates the error.** Glucose is a median 60-220 min old when a forecast is
  made, depending on how often the patient scans. With `--by timestamp` (every reading arrives
  instantly, which no live Libre system achieves) the same models score about 20 mg/dL at 30 min
  and 35 at 60 min.
- **The twin's gain comes from the doses after the last reading.** Live, it beats "last value"
  by about 6 mg/dL at both horizons, the most for HUPA0007P (72 to 57) and HUPA0003P (59 to 53).
  Without lag it does not beat "last value" (20.7 vs 20.3 at 30 min): the insulin and carb
  effect alone is not accurate enough yet.
- **Fitted taus vary widely** (insulin 30-70 min, carbs 20-60 min, often at the grid edge), so
  they also absorb errors of the simplified model. With 5-10 training days per patient they are
  noisy.
- **No model catches lows reliably.** The trend baseline flags the most, but most of its alarms
  are false.

# Next steps

1. **Pick the patient set.** Use the loader's per-patient flags. HUPA0009P has no glucose and
   HUPA0010P only scans: exclude them from glucose forecasting. HUPA0011P (no insulin), 0015P
   and 0018-0021P (no rapid insulin or carbs) can be used for glucose-only baselines, but not
   for models that need meals or insulin.
2. **Improve the glucose effect** (a first version is in "Glucose forecast" above). Ideas:
   model basal relative to the patient's usual rate instead of ignoring it, fit ISF per patient
   instead of trusting the pump settings, and estimate ISF and carb ratio for the Roche and pen
   patients, who have no Bolus Wizard settings.
3. **Reduce the effect of upload lag**: e.g. combine the twin with the trend of the last known
   readings, or report results by glucose age.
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
