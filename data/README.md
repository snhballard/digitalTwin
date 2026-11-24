# Dataset guide: HUPA-UCM diabetes dataset (raw)

**Source:** Hidalgo et al. (2024), *HUPA-UCM diabetes dataset*, Data in Brief 55, 110559.
https://doi.org/10.1016/j.dib.2024.110559
**Download:** https://data.mendeley.com/datasets/3hbcscwz44/1

Free-living data from people with type 1 diabetes: continuous glucose (CGM),
insulin pump events and wearable activity. Files in `data/raw/` are untouched originals.
The source files are in Spanish, and the format differs per device **and per pump brand**.

## Layout

25 patient folders, `HUPA00xxP`. IDs **08, 12 and 13 are absent**.

```
HUPA00xxP/
├── fitbit/                      one file per signal per day (see below)
├── free_style_sensor/           one file: FreeStyle Libre 2 export
└── <pump folder>/               depends on the patient (see below)
```

| Pump folder | Patients | Notes |
|---|---|---|
| `roche_insulin_pump/` | 0002, 0004, 0011, 0022, 0025 | Roche pump + glucometer export, `;`-separated |
| `medtronic_insulin_pump/` | 0001, 0003, 0005, 0006, 0007, 0009, 0010, 0016 | Medtronic CareLink export (see below) |
| *(none)* | 0014, 0015, 0017-0021, 0023, 0024, 0026-0028 | No pump data. Insulin and carbs, if any, come only from the Libre log |

HUPA0027P also has a `dexcom/` folder (Dexcom G6 CGM, see below).

## File naming

The date and patient ID are encoded in the file names, which matters because several
Fitbit files contain only a time of day.

| Source | Pattern | Example |
|---|---|---|
| Libre | `<ID>_free_style_sensor_<start>_<end>.csv` | `HUPA0001P_free_style_sensor_2018-06-13_2018-06-27.csv` |
| Roche | `<ID>_roche_insulin_pump_glucometer_<start>_<end>.csv` | `HUPA0002P_roche_insulin_pump_glucometer_2018-06-11_2018-06-28.csv` |
| Medtronic | `<ID>_medtronic_insulin_pump_&_sensor_<start>_<end>.csv` | `HUPA0001P_medtronic_insulin_pump_&_sensor_2018-06-13_2018-06-27.csv` |
| Fitbit calories | `<ID>_cals_<YYYY-MM-DD>.csv` | `HUPA0001P_cals_2018-06-13.csv` |
| Fitbit heart rate | `<ID>_heart_<YYYY-MM-DD>.csv` | `HUPA0001P_heart_2018-06-13.csv` |
| Fitbit steps | `<ID>_steps_<YYYY-MM-DD>.csv` | `HUPA0001P_steps_2018-06-13.csv` |
| Fitbit sleep | `<ID>_sleep_<YYYY-MM-DD>_night.csv` or `_nap_<n>.csv`, plus `_summary.csv` for each | `HUPA0001P_sleep_2018-06-20_nap_0.csv` |

Warnings:
- The Medtronic file name contains `&`. In a shell, **quote the path** or the command breaks.
- `<start>_<end>` in the pump and Libre names gives the recorded period. For HUPA0001P that is
  2018-06-13 to 2018-06-27 for both. The Fitbit files for the same patient run slightly past this
  (calories and steps to 07-04, heart rate to 06-30, sleep 06-14 to 06-28), so the Fitbit and
  glucose periods only partly overlap. Use the intersection as the replayable period.
- Only the Fitbit sleep file naming uses `night`/`nap_n`. A day can have several nap files.

## Sources at a glance

| Source | Signal | Native cadence | Type | Timestamp |
|---|---|---|---|---|
| Libre 2 | Historic glucose (mg/dL) | 15 min | periodic | varies per export, day-first (see Libre) |
| Libre 2 | Scanned glucose (mg/dL) | when the patient scans | event | same |
| Libre 2 | Rapid-acting insulin, carbs, notes | when logged | event | same |
| Roche pump | Basal rate (U/h) | changes at profile steps (hourly in samples) | state change | `dd/MM/yyyy` + `HH:mm` |
| Roche pump | Bolus (units, type) | when delivered | event | same |
| Roche pump | Carbs, fingerstick glucose | when logged | event | same |
| Roche pump | Pump stop / start | when it happens | event | same |
| Medtronic pump | Basal rate (U/h), temp basal (%) | at rate changes | state change | `Date` + `Time` (`H:mm:ss`), date format varies |
| Medtronic pump | Bolus, Bolus Wizard inputs (carbs in exchanges, BG) | when delivered | event | same |
| Medtronic pump | Suspend / resume, alarms, fingerstick BG | when it happens | event | same |
| Medtronic sensor | Sensor glucose (mg/dL), HUPA0001P only | 5 min | periodic | same |
| Fitbit | Heart rate (bpm) | irregular, about 1-5 s | irregular | `HH:mm:ss` only |
| Fitbit | Steps, calories | 1 min | periodic | `HH:mm:ss` only |
| Fitbit | Sleep stages | per stage segment | event (with duration) | ISO datetime |

## Fitbit (`fitbit/`)

| File type | Columns | Notes |
|---|---|---|
| calories | `dateTime,value` | **time of day only** (`HH:mm:ss`), 1-min rows. Date from file name |
| steps | `dateTime,value` | **time of day only**, 1-min rows. Date from file name |
| heart | `Time,Heart Rate` | **time of day only**, irregular spacing. Date from file name |
| sleep | `dateTime,Duration,State` | ISO datetime (`2019-03-28T22:53:30.000`), `Duration` in seconds (verify), states seen: wake / light / deep (others? verify) |
| sleep `_summary` | TODO | per-night/nap summary. Not needed for replay unless we use it |

Note the `dateTime` header on calories and steps is misleading: those files hold only the time.
Sleep is the one Fitbit file with a full datetime.

## FreeStyle Libre 2 (`free_style_sensor/`)

Parse with `notebooks/libre.py` (`read_libre`), which handles every variant below and maps
both header schemas to the same English column names. Spanish headers, **decimal comma**
(e.g. `4,0`, quoted as `"4,0"` in the comma-separated files), timestamps without seconds.

The exports are **not uniform**:

| Variant | Patients | Separator | Before header | Timestamp column / format |
|---|---|---|---|---|
| Legacy | 0001-0024 | tab or `;` (varies per patient) | patient ID line | `Hora`: `yyyy/MM/dd HH:mm` or `d/M/yy H:mm` |
| LibreView | 0025-0027 (2020 file) | `;` | report line + patient ID line | `Sello de tiempo del dispositivo`: `d/M/yy H:mm` |
| LibreView | 0027 (2021-22 files), 0028 | `,` | report line + patient ID line | same column: `dd-MM-yyyy HH:mm` |

Also: CR-only line endings in 0025-0027 (2020 file); extra trailing separators on data rows
in 0010; ~1300 blank trailing rows in 0024; LibreView files have no `ID` column; legacy `ID`
values are sometimes Excel-mangled (`1.61E+19`) and useless as keys. All dates are day-first.
Carbs are `raciones`/`porciones` (servings) in some exports and `gramos` in others.

Per-patient oddities: **HUPA0010P has no historic (15-min) glucose, only scans**. HUPA0009P's
file is an empty placeholder. HUPA0011P and 0016P include data from 2016. The two newest
HUPA0027P files are the same export (both 2019-11 to 2022-01 despite their names) — use one.

| Column | Meaning |
|---|---|
| `ID` | Record ID. Not monotonic in time and can repeat (see caveats) |
| `Hora` | Timestamp, `yyyy/MM/dd HH:mm` |
| `Tipo de registro` | Record type. `0` = historic glucose, `1` = scanned glucose, `4` = rapid-acting insulin (verify the full code list) |
| `Histórico glucosa (mg/dL)` | Automatic 15-min CGM reading (type 0) |
| `Glucosa leída (mg/dL)` | Reading from a manual scan (type 1) |
| `Insulina de acción rápida (unidades)` | Rapid-acting insulin dose (+ a "sin valor numérico" flag column) |
| `Carbohidratos (gramos)` | Carbs (+ a "sin valor numérico" flag column) |
| `Insulina de acción lenta (unidades)` | Long-acting insulin dose (+ flag column) |
| `Notas`, `Glucosa de la tira`, `Cetonas` | Free-text notes, strip glucose, ketones |
| `Insulina comida / corrección / cambio usuario` | Meal, correction and user-adjusted insulin |
| `Hora anterior`, `Hora actualizada` | Previous / updated time (for edited records) |

## Roche insulin pump (`roche_insulin_pump/`)

Parse with `notebooks/roche.py` (`read_roche`; parser column names in brackets below).
Semicolon-separated, UTF-8, Spanish headers, decimal point, `dd/MM/yyyy` date and `H:mm`
time in **separate** columns. Two header layouts:

- 0002, 0011: `Nombre;NHC;Fecha;...` (21 columns). `Nombre` holds the patient ID on every row, `NHC` is empty.
- 0004, 0022, 0025: `NHC;Fecha;...` (20 columns), with the ID only on the first row.

Parse by column name, not position. **Row order differs**: newest first in 0002, 0004 and
0011, oldest first in 0022 and 0025. Despite `&_sensor` in some file names, **no Roche file
has CGM data**: `Glucemia` is fingerstick glucose, a few readings per day. HUPA0011P is
glucometer-only (`no_insulin`); HUPA0025P has no glucose or carbs, only insulin. HUPA0004P
starts in April 2018, three months before its file-name window.

| Column | Meaning |
|---|---|
| `Nombre` / `NHC` | Patient ID (which of the two is filled varies; may be absent) |
| `Fecha`, `Hora` [`timestamp`] | Date, time. 0002 has daily-total rows with a date but no time |
| `Hito` [`milestone`] | Meal-time label: `Antes`/`Despues` + `Desayuno`/`Comida`/`Cena` (before/after breakfast/lunch/dinner), `Antes Dormir`, `Noche` |
| `Glucemia`, `Unidad Glucemia` [`bg_reading`] | Fingerstick glucose, always `mg/dL` |
| `Pre&Post` [`meal_relation`] | `PRE` / `POST` meal |
| `Hidratos de Carbono` [`carbs_g`] | Carbohydrates in **grams** (values up to 150 rule out servings) |
| `Insulina 1-3` | Always empty |
| `Tipo de Bolo`, `Unidades` [`bolus_units`] | Bolus type (`Std`, or empty in 0022/0025) and units delivered |
| `Dosis Basal (UI/H)` [`basal_rate`] | Basal **rate** in U/h, valid until the next change |
| `Perfil` | Basal profile number |
| `Total Bolo`, `Total Basal y Bolo` | Daily totals |
| `Eventos S.I.` [`pump_event`, `temp_basal_percent`] | `Parada`/`Paro` = stop, `Arranque`/`Puesta en servicio` = start. A bare number (`0`, `60`, `70`, ...) is an **active temporary basal in percent**, repeated hourly while it runs, ended by `Fin de TBR` or `Fin de TBR (cancelada)`. Also clock changes (`Hora / fecha ...`) |
| `Evento`, `Comentarios` [`event_code`, `comment`] | Device codes (`W1`, `E4`, ...) and free text, e.g. `Hora de dormir` (bedtime), `Cartucho cambiado` (cartridge changed). The filler text `no text available: null idioma: es` is stripped |

Pump suspensions: a `Parada` row followed later by an `Arranque` row marks a period with
no basal delivery. Example (HUPA0002P, 2018-06-28): stop 07:58, start 08:08, then another stop at 09:31.
The basal value on those rows is the rate in effect, not necessarily what was delivered
(verify). The twin needs a "pump suspended" state and should not treat the last basal
rate as still running.

## Dexcom G6 (`dexcom/`, HUPA0027P only)

Parse with `notebooks/dexcom.py` (`read_dexcom`). Dexcom Clarity export: quoted,
`;`-separated, Spanish headers, ISO timestamps (`2022-10-26T00:04:18`), decimal comma.
The first rows are patient, device and alert-setting records with no timestamp.

- **Glucose (`Niveles estimados de glucosa`) is raw, every 5 min**, 2022-10-26 to 2023-01-23
  (24,852 readings, a few gaps of up to 16 h). Out-of-range readings are the text `Nivel alto`
  / `Nivel bajo` instead of a number.
- Also logged: insulin (rapid / long-acting, units), carbs, calibrations, exercise, health
  (illness, stress, alcohol).
- Carbs are labelled grams but the values are 1-10, so they are almost certainly **servings**.
- **This period does not overlap HUPA0027P's Fitbit data**, which ends 2022-02-05.

## Medtronic insulin pump (`medtronic_insulin_pump/`)

Parse with `notebooks/medtronic.py` (`read_medtronic`). CareLink export, `;`-separated,
English headers, decimal **point**, **rows in reverse chronological order**. Layout:

1. Line 0-1: metadata (name, patient ID, export start/end, device names). Line 1 is not
   always aligned with line 0, so the parser finds the export window by pattern.
2. Lines 2-4: filler, including `Device data shown may exceed selected date range.` This is
   true: all files except 0010 have data from before the export window (up to ~3.5 months
   for HUPA0006P). Clip to the window.
3. One or more sections, each a marker row (`-------;<device>;Pump;<serial>;-------`) and a
   header row `Index;Date;Time;...`. The 47 columns are identical in every file and section.

| Patient | Pump | Sections |
|---|---|---|
| 0001, 0003, 0005, 0007, 0009, 0010 | Paradigm Veo 754 | Pump; 0001/0003/0005 also have a `Sensor` section, **only 0001's has data** |
| 0006, 0016 | MiniMed 640G | Pump; 0006 also has an unmarked section with only `Start/End of the day` markers |

Dates are `dd/MM/yyyy`, except `yyyy/MM/dd` (0003) and `d/MM/yy` (0010). The marker rows'
device names and serials are not reliable (0006 is a 640G but its marker says Paradigm Veo).
`Index` is Excel-mangled in some files (`1.468.800.000`), so it is useless for ordering.

| Columns (parser name) | Meaning |
|---|---|
| `timestamp` | Parsed from `Date` + `Time` |
| `basal_rate` | Basal rate in U/h, written when it changes and at profile steps. `0` during a suspend |
| `temp_basal_amount`, `temp_basal_type`, `temp_basal_duration` | Temporary basal. Type is always `Percent` here |
| `bolus_type` | `Normal`, `Square`, or `Dual (normal part)` + `Dual (square part)` as two rows |
| `bolus_volume_selected`, `bolus_volume_delivered` | Units programmed / actually delivered |
| `bolus_duration` | Duration of square / dual-square boluses |
| `bwz_*` | Bolus Wizard: estimate, carb input (**exchanges**, ~10 g), carb ratio (U/exchange), insulin sensitivity, BG input, active insulin |
| `bg_reading`, `sensor_calibration_bg` | Fingerstick glucose / glucose used to calibrate the sensor |
| `sensor_glucose`, `isig_value` | CGM reading (5 min) and raw sensor current |
| `suspend` | `USER_SUSPEND`, `LOWSG_SUSPEND`, `LOW_SUSPEND_*`, `ALARM_SUSPEND`, `NOTSEATED_SUSPEND` start a suspension; `NORMAL_PUMPING`, `USER_RESTART_BASAL`, `AUTO_RESUME_*` end it |
| `alarm` | e.g. `LOW SG`, `HIGH PREDICTED`, `METER BG NOW`, `PUMP ALARM LOW RESERVOIR` |
| `prime_type`, `prime_volume_delivered`, `rewind` | Reservoir / tubing changes. Prime insulin is not delivered to the body |
| `event_marker` | `Start of the day` / `End of the day`, occasionally `Meal: <n>exchanges` |

Pitfalls:
- **640G pumps log every bolus twice**: a programmed row with `bolus_volume_delivered` empty,
  then the delivered row. Sum only `bolus_volume_delivered`. `bolus_number` repeats across
  days and does not pair the rows.
- **Many exact duplicate rows** (e.g. two identical basal rows at the same time; 144-682 per
  file). Drop duplicates ignoring `index` before use.
- Basal is a step function, as for Roche: hold the latest rate until the next change or suspend.

## Replay event table (`notebooks/loader.py`)

```bash
python notebooks/loader.py [data/raw] [data/processed/events]
```

Writes one CSV per patient: every reading or event at its native time, sorted, with no
interpolation, resampling or summing. About 1.6 GB in total, mostly 1-5 s Fitbit heart rate
(HUPA0027P alone is ~1 GB), so **do not commit the output**.

| Column | Meaning |
|---|---|
| `timestamp` | When it was measured or happened (device local time, no timezone) |
| `available_at` | When a live system would have had it. Equals `timestamp`, except Libre historic glucose (see below) |
| `signal` | See the table below |
| `value`, `unit` | Numeric value (empty for suspend/resume/note events) |
| `source` | `libre`, `medtronic`, `roche`, `dexcom`, `fitbit` |
| `detail` | Bolus type and duration, suspend reason, temp-basal start/end, sleep stage, note text |

| Signal | Unit | Source | Notes |
|---|---|---|---|
| `glucose` | mg/dL | Libre historic | Main glucose stream, every 15 min |
| `glucose_scan` | mg/dL | Libre scans | When the patient scanned |
| `glucose_alt` | mg/dL | Medtronic sensor / Dexcom | Separate 5-min CGM, never merged into `glucose`. Only HUPA0001P has it inside its window (Dexcom does not overlap HUPA0027P's Fitbit period) |
| `fingerstick` | mg/dL | pump, else Libre strip | |
| `bolus` | U | pump, else Libre | Medtronic: delivered volume only (640G double rows removed) |
| `long_insulin` | U | Libre | Long-acting insulin (pen users) |
| `basal_rate` | U/h | pump | A rate that holds until the next change |
| `temp_basal` | % | pump | Start rows, plus `100` at the end (Roche `Fin de TBR`; Medtronic start + duration, as scheduled, or `cancelled`). Informational: both pumps already log the changed rate in `basal_rate` |
| `pump_suspend`, `pump_resume` | | pump | Reason in `detail` |
| `carbs` | g | pump, else Libre | Servings and exchanges converted at 10 g |
| `heart_rate`, `steps`, `calories`, `sleep` | bpm, steps/min, kcal/min, s | Fitbit | Sleep: one row per stage segment, `value` = duration |
| `note` | | Libre | Free-text notes (e.g. `70%basal 45min`, `139 capilar`) |
| `isf`, `carb_ratio` | mg/dL/U, g/U | Medtronic | Bolus Wizard settings in effect at each wizard use (insulin sensitivity; carb ratio converted from U/exchange at 10 g). Settings, not measurements: they do not count toward the replay window |
| `active_insulin` | U | Medtronic | The pump's estimate of bolus insulin still active, logged at each Bolus Wizard use before the new bolus. Depends on the pump's active-insulin-time setting. Not part of the replay window either |

Decisions:
- **One source per signal per patient, never merged in a window**: the pump if its file
  records that signal, otherwise the Libre log. Pump logs are far more complete (e.g. HUPA0016P:
  343 delivered boluses on the pump vs 88 in the Libre log).
- **Replay by measurement time.** A Libre historic reading only reaches the reader or app at
  the next scan (sensor memory: 8 h), so `available_at` is that scan time, or empty if no scan
  followed within 8 h. Median lag is 1-2.5 h (90th percentile 3-6 h). Use `available_at` when
  evaluating real-time forecasts, or the model sees glucose a live system would not have had yet.
  Pump and Fitbit data are assumed available immediately.
- **Replay window** = the period every source of the patient covers (Fitbit days, glucose and
  pump), and everything is clipped to it. This drops pre-study history (e.g. 2016 Libre data,
  months of earlier pump history).
- Exact duplicate events are dropped.

Per-patient flags printed by the loader: HUPA0009P has **no glucose at all**; HUPA0010P has
only scans; HUPA0015P has no scans (so `available_at` is unknown); **no rapid insulin or carbs
are recorded** in the window for HUPA0015P and 0018-0021 (0011 has carbs but no insulin).

Not handled yet: device clock changes (logged as Libre `time_previous`/`time_updated`, Medtronic
`New Device Time`, Roche `Hora / fecha ...`; the loader counts them but does not apply them),
daylight-saving switches inside windows, clock alignment between devices, and Fitbit non-wear
(recorded as 0 steps, not as gaps).

## Known caveats (relevant to the twin)

1. **Libre glucose is natively 15 min.** The 5-min series in our presentation was
   interpolated. For replay we use the native readings plus the irregular scan readings.
2. **Libre rows are out of time order.** `ID` can repeat and rows are not sorted by `Hora`
   (e.g. a 17:57 row before a 17:45 row in HUPA0004P). Sort by timestamp after parsing.
3. **Pump row order varies**: Medtronic and most Roche files are newest first, Roche 0022 and
   0025 oldest first. Always sort by timestamp.
4. **Basal is a rate, not an event.** It is a step function that holds until the next
   change or a pump stop, so it needs "latest value" semantics, not summing per interval.
5. **Two pump brands, and 12 patients with no pump file.** Each brand has its own parser, and
   patients without pump data need a different insulin source (Libre log).
6. **Possible duplication.** Insulin and carbs can appear in both the Libre log and the
   pump log. Resolved in the loader: one source per signal per patient (see below).
7. **Missing is not zero.** Absence of a dose or meal entry does not prove none occurred.
8. **Fitbit files have no date** (except sleep). The date comes from the file name.
9. **Periods differ per source.** Fitbit days extend past or stop short of the glucose/pump window.
10. **Clock alignment** between Libre, pump and Fitbit is not guaranteed. TODO: check.
11. **Language and formats differ per device** (decimal comma, date formats, separators).