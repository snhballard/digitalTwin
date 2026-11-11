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
| `roche_insulin_pump/` | e.g. 0002, 0004 | Roche pump + glucometer export, `;`-separated |
| `medtronic_insulin_pump/` | e.g. 0001 | Medtronic pump + sensor export. **Format not yet documented (TODO)** |
| *(none)* | e.g. 0020 | No pump data. Insulin and carbs, if any, come only from the Libre log |

TODO: list the pump type for all 25 patients (generate with a script, see the loader).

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
| Libre 2 | Historic glucose (mg/dL) | 15 min | periodic | `yyyy/MM/dd HH:mm` |
| Libre 2 | Scanned glucose (mg/dL) | when the patient scans | event | same |
| Libre 2 | Rapid-acting insulin, carbs, notes | when logged | event | same |
| Roche pump | Basal rate (U/h) | changes at profile steps (hourly in samples) | state change | `dd/MM/yyyy` + `HH:mm` |
| Roche pump | Bolus (units, type) | when delivered | event | same |
| Roche pump | Carbs, fingerstick glucose | when logged | event | same |
| Roche pump | Pump stop / start | when it happens | event | same |
| Medtronic pump | TODO | TODO | TODO | TODO |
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

Tab-separated, Spanish headers, **decimal comma** (e.g. `4,0`), timestamps without seconds.
The export may start with a line containing only the patient ID, before the header row
(seen in HUPA0004P; verify for the other patients).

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

Semicolon-separated, Spanish headers, `dd/MM/yyyy` date and `HH:mm` time in **separate**
columns, **rows in reverse chronological order**. Seen headers:

- HUPA0002P: starts with `Nombre;NHC;Fecha;Hora;...`. `Nombre` holds the patient ID on every row and `NHC` is empty.
- HUPA0004P sample: starts with `NHC;Fecha;Hora;...`, with the ID only on the first row.

So the column layout is **not identical across patients**. Parse by column name, not position.

| Column | Meaning |
|---|---|
| `Nombre` / `NHC` | Patient ID (which of the two is filled varies; may be absent) |
| `Fecha`, `Hora` | Date, time |
| `Hito` | Milestone label, e.g. `Antes Desayuno` (before breakfast), `Noche` (night) |
| `Glucemia`, `Unidad Glucemia` | Fingerstick glucose and unit (`mg/dL`) |
| `Pre&Post` | Before/after meal flag (TODO: no example yet) |
| `Hidratos de Carbono` | Carbohydrates. Example: `10` logged at 09:21 with `Antes Desayuno`. **Unit unclear: grams or 10 g servings (verify)** |
| `Insulina 1-3` | TODO |
| `Tipo de Bolo`, `Unidades` | Bolus type (seen: `Std`) and units delivered. Example: `Std`, 3.3 U at 09:22 |
| `Dosis Basal (UI/H)` | Basal **rate** in U/h, valid until the next change |
| `Perfil` | Basal profile number |
| `Total Bolo`, `Total Basal y Bolo` | Daily totals, written at 00:00 |
| `Eventos S.I.` | Pump events: `Parada` = stop/suspend, `Arranque` = start/resume |
| `Evento`, `Comentarios` | Free text, e.g. `Hora de dormir` (bedtime) |

Pump suspensions: a `Parada` row followed later by an `Arranque` row marks a period with
no basal delivery. Example (HUPA0002P, 2018-06-28): stop 07:58, start 08:08, then another stop at 09:31.
The basal value on those rows is the rate in effect, not necessarily what was delivered
(verify). The twin needs a "pump suspended" state and should not treat the last basal
rate as still running.

## Known caveats (relevant to the twin)

1. **Libre glucose is natively 15 min.** The 5-min series in our presentation was
   interpolated. For replay we use the native readings plus the irregular scan readings.
2. **Libre rows are out of time order.** `ID` can repeat and rows are not sorted by `Hora`
   (e.g. a 17:57 row before a 17:45 row in HUPA0004P). Sort by timestamp after parsing.
3. **Pump rows are in reverse order**, the opposite of what a replay needs.
4. **Basal is a rate, not an event.** It is a step function that holds until the next
   change or a pump stop, so it needs "latest value" semantics, not summing per interval.
5. **Two pump brands, and one patient with no pump file.** Each needs its own parser, and
   patients without pump data need a different insulin source (Libre log).
6. **Possible duplication.** Insulin and carbs can appear in both the Libre log and the
   pump log. TODO: decide the source of truth per signal and patient.
7. **Missing is not zero.** Absence of a dose or meal entry does not prove none occurred.
8. **Fitbit files have no date** (except sleep). The date comes from the file name.
9. **Periods differ per source.** Fitbit days extend past or stop short of the glucose/pump window.
10. **Clock alignment** between Libre, pump and Fitbit is not guaranteed. TODO: check.
11. **Language and formats differ per device** (decimal comma, date formats, separators).