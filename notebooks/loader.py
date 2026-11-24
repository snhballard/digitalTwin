"""Build one replayable event table per patient from the raw HUPA-UCM files.

    python notebooks/loader.py [data/raw] [data/processed/events]

Each row is one reading or event at its native time; nothing is interpolated or summed.
Columns: timestamp (measurement time), available_at (when a live system would have it),
signal, value, unit, source, detail. Decisions (see data/README.md, "Replay event table"):
- One source per signal per patient: the pump if its file records the signal, else Libre.
- `glucose` is Libre historic; Medtronic sensor / Dexcom go to `glucose_alt`, never merged.
- Libre historic readings become available at the next scan within 8 h.
- Carbs in servings / exchanges are converted at 10 g each.
- Events are deduplicated and clipped to the window every source of the patient covers.
"""
import sys
from pathlib import Path

import pandas as pd

from dexcom import read_dexcom
from fitbit import read_fitbit
from libre import read_libre
from medtronic import read_medtronic
from roche import read_roche

GRAMS_PER_SERVING = 10
LIBRE_MEMORY = pd.Timedelta(hours=8)
COLUMNS = ["timestamp", "available_at", "signal", "value", "unit", "source", "detail"]
MEDTRONIC_SUSPEND = {"USER_SUSPEND", "LOWSG_SUSPEND", "LOW_SUSPEND_USER_SELECTED",
                     "LOW_SUSPEND_NO_RESPONSE", "ALARM_SUSPEND", "NOTSEATED_SUSPEND"}
MEDTRONIC_RESUME = {"NORMAL_PUMPING", "USER_RESTART_BASAL", "AUTO_RESUME_COMPLETE",
                    "AUTO_RESUME_REDUCED"}
ROCHE_SUSPEND = {"Parada", "Paro"}
ROCHE_RESUME = {"Arranque", "Puesta en servicio"}
ROCHE_TBR_END = {"Fin de TBR", "Fin de TBR (cancelada)"}


def events(ts, signal, value, unit, source, detail=None):
    return pd.DataFrame({
        "timestamp": pd.Series(ts).reset_index(drop=True),
        "signal": signal,
        "value": pd.Series(value, dtype="float64").reset_index(drop=True)
        if not isinstance(value, float) else value,
        "unit": unit,
        "source": source,
        "detail": (pd.Series(detail).reset_index(drop=True).astype("string")
                   if detail is not None else pd.NA),
    })


def libre_events(df):
    df = df[df["timestamp"].notna()]
    hist = df[df["glucose_historic"].notna()]
    scans = df[df["glucose_scan"].notna()]
    carbs = df["carbs_g"] if "carbs_g" in df else pd.Series(float("nan"), index=df.index)
    if "carbs_servings" in df:
        carbs = carbs.fillna(df["carbs_servings"] * GRAMS_PER_SERVING)
    out = {
        "glucose": events(hist["timestamp"], "glucose", hist["glucose_historic"], "mg/dL", "libre"),
        "glucose_scan": events(scans["timestamp"], "glucose_scan", scans["glucose_scan"],
                               "mg/dL", "libre"),
        "fingerstick": events(df.loc[df["glucose_strip"].notna(), "timestamp"], "fingerstick",
                              df["glucose_strip"].dropna(), "mg/dL", "libre"),
        "bolus": events(df.loc[df["rapid_insulin"].notna(), "timestamp"], "bolus",
                        df["rapid_insulin"].dropna(), "U", "libre"),
        "long_insulin": events(df.loc[df["long_insulin"].notna(), "timestamp"], "long_insulin",
                               df["long_insulin"].dropna(), "U", "libre"),
        "carbs": events(df.loc[carbs > 0, "timestamp"], "carbs", carbs[carbs > 0], "g", "libre"),
        "note": events(df.loc[df["notes"].notna(), "timestamp"], "note", float("nan"), None,
                       "libre", df["notes"].dropna()),
    }
    # A historic reading reaches the reader/app at the next scan, if within the sensor memory
    g = out["glucose"].sort_values("timestamp").reset_index(drop=True)
    s = pd.DataFrame({"timestamp": scans["timestamp"].sort_values().dropna().values})
    s["available_at"] = s["timestamp"]
    g = pd.merge_asof(g, s, on="timestamp", direction="forward", tolerance=LIBRE_MEMORY)
    out["glucose"] = g
    return out


def medtronic_events(df):
    pump = df[df["section"] != "Sensor"]
    bolus = pump[pump["bolus_volume_delivered"].notna()]
    temp_all = pump[pump["temp_basal_amount"].notna()]
    # A row with zero duration cancels the running temp basal; it does not start one
    cancel = temp_all[temp_all["temp_basal_duration"] == pd.Timedelta(0)]
    temp = temp_all.drop(cancel.index)
    susp = pump[pump["suspend"].isin(MEDTRONIC_SUSPEND)]
    res = pump[pump["suspend"].isin(MEDTRONIC_RESUME)]
    carbs = pump[pump["bwz_carb_input"] > 0]
    sg = df[df["sensor_glucose"].notna()]
    wiz = pump[pump["bwz_insulin_sensitivity"].notna()]
    ratio = wiz[wiz["bwz_carb_ratio"] > 0]
    active = pump[pump["bwz_active_insulin"].notna()]
    detail = bolus["bolus_type"] + bolus["bolus_duration"].map(
        lambda d: f" over {d}" if pd.notna(d) else "")
    return {
        "bolus": events(bolus["timestamp"], "bolus", bolus["bolus_volume_delivered"], "U",
                        "medtronic", detail),
        "basal_rate": events(pump.loc[pump["basal_rate"].notna(), "timestamp"], "basal_rate",
                             pump["basal_rate"].dropna(), "U/h", "medtronic"),
        "temp_basal": pd.concat([
            events(temp["timestamp"], "temp_basal", temp["temp_basal_amount"], "%", "medtronic",
                   "start, " + temp["temp_basal_duration"].astype(str)),
            events(temp["timestamp"] + temp["temp_basal_duration"], "temp_basal", 100.0, "%",
                   "medtronic", pd.Series("scheduled end", index=temp.index)),
            events(cancel["timestamp"], "temp_basal", 100.0, "%", "medtronic",
                   pd.Series("cancelled", index=cancel.index)),
        ]),
        "pump_suspend": events(susp["timestamp"], "pump_suspend", float("nan"), None,
                               "medtronic", susp["suspend"]),
        "pump_resume": events(res["timestamp"], "pump_resume", float("nan"), None, "medtronic",
                              res["suspend"]),
        "carbs": events(carbs["timestamp"], "carbs",
                        carbs["bwz_carb_input"] * GRAMS_PER_SERVING, "g", "medtronic"),
        "fingerstick": events(pump.loc[pump["bg_reading"].notna(), "timestamp"], "fingerstick",
                              pump["bg_reading"].dropna(), "mg/dL", "medtronic"),
        "glucose_alt": events(sg["timestamp"], "glucose_alt", sg["sensor_glucose"], "mg/dL",
                              "medtronic"),
        # Bolus Wizard settings in effect at each wizard use; carb ratio is U/exchange
        "isf": events(wiz["timestamp"], "isf", wiz["bwz_insulin_sensitivity"], "mg/dL/U",
                      "medtronic"),
        "carb_ratio": events(ratio["timestamp"], "carb_ratio",
                             GRAMS_PER_SERVING / ratio["bwz_carb_ratio"], "g/U", "medtronic"),
        # The pump's own estimate of bolus insulin still active, before the new bolus
        "active_insulin": events(active["timestamp"], "active_insulin",
                                 active["bwz_active_insulin"], "U", "medtronic"),
    }


def roche_events(df):
    df = df[df["timestamp"].notna()]
    ev = df["pump_event"]
    tbr = df[df["temp_basal_percent"].notna()]
    tbr_end = df[ev.isin(ROCHE_TBR_END)]
    bolus = df[df["bolus_units"].notna()]
    return {
        "bolus": events(bolus["timestamp"], "bolus", bolus["bolus_units"], "U", "roche",
                        bolus["bolus_type"]),
        "basal_rate": events(df.loc[df["basal_rate"].notna(), "timestamp"], "basal_rate",
                             df["basal_rate"].dropna(), "U/h", "roche"),
        "temp_basal": pd.concat([
            events(tbr["timestamp"], "temp_basal", tbr["temp_basal_percent"], "%", "roche",
                   pd.Series("active", index=tbr.index)),
            events(tbr_end["timestamp"], "temp_basal", 100.0, "%", "roche", tbr_end["pump_event"]),
        ]),
        "pump_suspend": events(df.loc[ev.isin(ROCHE_SUSPEND), "timestamp"], "pump_suspend",
                               float("nan"), None, "roche", ev[ev.isin(ROCHE_SUSPEND)]),
        "pump_resume": events(df.loc[ev.isin(ROCHE_RESUME), "timestamp"], "pump_resume",
                              float("nan"), None, "roche", ev[ev.isin(ROCHE_RESUME)]),
        "carbs": events(df.loc[df["carbs_g"] > 0, "timestamp"], "carbs",
                        df.loc[df["carbs_g"] > 0, "carbs_g"], "g", "roche"),
        "fingerstick": events(df.loc[df["bg_reading"].notna(), "timestamp"], "fingerstick",
                              df["bg_reading"].dropna(), "mg/dL", "roche"),
    }


def fitbit_events(fb):
    sleep = fb["sleep"]
    return {
        "heart_rate": events(fb["heart_rate"]["timestamp"], "heart_rate",
                             fb["heart_rate"]["value"], "bpm", "fitbit"),
        "steps": events(fb["steps"]["timestamp"], "steps", fb["steps"]["value"], "steps/min",
                        "fitbit"),
        "calories": events(fb["calories"]["timestamp"], "calories", fb["calories"]["value"],
                           "kcal/min", "fitbit"),
        "sleep": events(sleep["timestamp"], "sleep", sleep["duration"].dt.total_seconds(), "s",
                        "fitbit", sleep["state"] + " (" + sleep["kind"] + ")"),
    }


def coverage(ev):
    t = ev["timestamp"].dropna()
    return (t.min(), t.max()) if len(t) else None


def load_patient(pdir, clip=True):
    """Return (events, info) for one patient folder."""
    pdir = Path(pdir)
    info = {"patient": pdir.name, "flags": [], "sources": {}, "clock_changes": 0}

    libre = [read_libre(f)[0] for f in sorted((pdir / "free_style_sensor").glob("*.csv"))]
    libre = pd.concat(libre, ignore_index=True).drop_duplicates() if libre else None
    lib = libre_events(libre) if libre is not None else {}
    if libre is not None:
        changed = [libre[c].notna() for c in ("time_previous", "time_updated") if c in libre]
        info["clock_changes"] += int(pd.concat(changed, axis=1).any(axis=1).sum()) if changed else 0

    pump, pump_name = {}, None
    for f in sorted(pdir.glob("medtronic_insulin_pump/*.csv")):
        df, _ = read_medtronic(f)
        pump, pump_name = medtronic_events(df), "medtronic"
        info["clock_changes"] += int(df["new_device_time"].notna().sum())
    for f in sorted(pdir.glob("roche_insulin_pump/*.csv")):
        df = read_roche(f)
        pump, pump_name = roche_events(df), "roche"
        info["clock_changes"] += int(df["pump_event"].str.startswith("Hora /", na=False).sum())

    fitbit, days = read_fitbit(pdir / "fitbit")
    fit = fitbit_events(fitbit)

    chosen = dict(fit)
    for sig in ("glucose", "glucose_scan", "long_insulin", "note"):
        if sig in lib:
            chosen[sig] = lib[sig]
    for sig in ("basal_rate", "temp_basal", "pump_suspend", "pump_resume", "glucose_alt", "isf",
                "carb_ratio", "active_insulin"):
        if sig in pump:
            chosen[sig] = pump[sig]
    for sig in ("bolus", "carbs", "fingerstick"):
        if sig in pump and len(pump[sig]):
            chosen[sig] = pump[sig]
        elif sig in lib:
            chosen[sig] = lib[sig]
    for f in sorted(pdir.glob("dexcom/*.csv")):
        dx = read_dexcom(f)
        egv = dx[(dx["event_type"] == "egv") & dx["glucose"].notna()]
        chosen["glucose_alt"] = events(egv["timestamp"], "glucose_alt", egv["glucose"], "mg/dL",
                                       "dexcom")
    info["sources"] = {sig: (ev["source"].iloc[0] if len(ev) else None)
                       for sig, ev in chosen.items()}

    ev = pd.concat([e for e in chosen.values() if len(e)], ignore_index=True)
    if "available_at" not in ev:
        ev["available_at"] = pd.NaT
    # Historic glucose without a scan within 8 h keeps NaT: it never reached a live system
    live = ev["signal"] != "glucose"
    ev.loc[live, "available_at"] = ev.loc[live, "timestamp"]
    if "glucose" in chosen and len(chosen["glucose"]) and not len(chosen.get("glucose_scan", [])):
        info["flags"].append("no scans, so available_at of historic glucose is unknown")
    ev = ev.dropna(subset=["timestamp"]).drop_duplicates(
        subset=["timestamp", "signal", "value", "source", "detail"])

    # Replay window: where every source this patient has is recording
    glucose = chosen.get("glucose")
    if glucose is None or glucose.empty:
        glucose = chosen.get("glucose_scan")
        info["flags"].append("no historic glucose" if glucose is not None and len(glucose)
                             else "no glucose at all")
    spans = [(pd.Timestamp(days[0]), pd.Timestamp(days[-1]) + pd.Timedelta("1D") - pd.Timedelta("1s"))]
    if glucose is not None and len(glucose):
        spans.append(coverage(glucose))
    if pump_name:
        pump_span = [coverage(e) for e in pump.values() if len(e) and e["source"].iloc[0] == pump_name
                     and e["signal"].iloc[0] not in ("glucose_alt", "isf", "carb_ratio", "active_insulin")]
        spans.append((min(s[0] for s in pump_span), max(s[1] for s in pump_span)))
    start, end = max(s[0] for s in spans), min(s[1] for s in spans)
    info.update(pump=pump_name, window=(start, end), events_before_clip=len(ev))
    if start >= end:
        info["flags"].append("sources do not overlap")
    if clip:
        ev = ev[(ev["timestamp"] >= start) & (ev["timestamp"] <= end)]
    ev = ev.sort_values(["timestamp", "signal"], kind="stable").reset_index(drop=True)
    for sig in ("bolus", "carbs"):
        if not (ev["signal"] == sig).any():
            info["flags"].append(f"no {sig} in window")
    return ev[COLUMNS], info


def main():
    root = Path(__file__).resolve().parents[1]
    raw = Path(sys.argv[1]) if len(sys.argv) > 1 else root / "data" / "raw"
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else root / "data" / "processed" / "events"
    out.mkdir(parents=True, exist_ok=True)
    for pdir in sorted(raw.glob("HUPA*P")):
        ev, info = load_patient(pdir)
        ev.to_csv(out / f"{pdir.name}.csv", index=False)
        start, end = info["window"]
        counts = ev["signal"].value_counts().to_dict()
        print(f"{pdir.name} pump={info['pump']} window={start} -> {end} "
              f"({(end - start).total_seconds() / 86400:.1f} d) events={len(ev)} "
              f"clock_changes={info['clock_changes']} flags={info['flags']}")
        print(f"  sources={info['sources']}")
        print(f"  counts={counts}")


if __name__ == "__main__":
    main()
