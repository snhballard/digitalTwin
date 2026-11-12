"""Inventory of the raw HUPA-UCM data. Run from the repo root:
    python notebooks/inventory.py > data/inventory.txt
Answers the open TODOs in data/README.md in one go.
"""
import re
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

from libre import read_libre
from medtronic import read_medtronic
from roche import read_roche
from dexcom import read_dexcom

# Usage: python notebooks/inventory.py [path/to/data/raw]
# Default: data/raw relative to the repo root (the parent of this script's folder).
RAW = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "data" / "raw"
if not RAW.is_dir() or not list(RAW.glob("HUPA*P")):
    sys.exit(f"No HUPA*P folders found in {RAW.resolve()}. Pass the path to data/raw as an argument.")
print(f"Scanning {RAW.resolve()}", flush=True)


def date_range_from_names(files):
    dates = sorted(d for f in files for d in re.findall(r"\d{4}-\d{2}-\d{2}", f.name))
    return (dates[0], dates[-1], len(set(dates))) if dates else (None, None, 0)


def summarize_medtronic(path):
    df, info = read_medtronic(path)
    t = df["timestamp"]
    print(f"  devices={info['devices']} export window={info['export_start']} -> {info['export_end']}")
    print(f"  sections={info['sections']} rows={len(df)} unparsed timestamps={int(t.isna().sum())}")
    print(f"  data range={t.min()} -> {t.max()} | rows newer than previous row: "
          f"{int((t.diff() > pd.Timedelta(0)).sum())} | duplicate rows (ignoring index): "
          f"{int(df.drop(columns='index').duplicated().sum())}")
    bolus = df[df["bolus_type"].notna()]
    print(f"  bolus rows={len(bolus)} delivered={int(bolus['bolus_volume_delivered'].notna().sum())} "
          f"types={dict(Counter(bolus['bolus_type']))}")
    print(f"  basal rate rows={int(df['basal_rate'].notna().sum())} temp basal="
          f"{int(df['temp_basal_amount'].notna().sum())} | suspend events="
          f"{dict(Counter(df['suspend'].dropna()))}")
    print(f"  bg readings={int(df['bg_reading'].notna().sum())} carb inputs (exchanges, >0)="
          f"{int((df['bwz_carb_input'] > 0).sum())} alarms={int(df['alarm'].notna().sum())}")
    sg = df.loc[df["sensor_glucose"].notna(), "timestamp"].sort_values()
    if len(sg):
        print(f"  sensor glucose={len(sg)} {sg.min()} -> {sg.max()} "
              f"median step={sg.diff().median()}")


def summarize_roche(path):
    df = read_roche(path)
    t = df["timestamp"].dropna()
    order = "newest first" if (t.diff() < pd.Timedelta(0)).mean() > 0.5 else "oldest first"
    print(f"  columns={list(df.columns)}")
    print(f"  rows={len(df)} date-only rows={int(df['timestamp'].isna().sum())} "
          f"range={t.min()} -> {t.max()} order={order} | "
          f"duplicate rows: {int(df.duplicated().sum())}")
    print(f"  bg readings={int(df['bg_reading'].notna().sum())} carbs={int(df['carbs_g'].notna().sum())} "
          f"e.g. {df['carbs_g'].dropna().unique()[:8].tolist()} | meal_relation="
          f"{dict(Counter(df['meal_relation'].dropna()))}")
    print(f"  boluses={int(df['bolus_units'].notna().sum())} types={dict(Counter(df['bolus_type'].dropna()))} "
          f"| basal rows={int(df['basal_rate'].notna().sum())} "
          f"temp basal rows={int(df['temp_basal_percent'].notna().sum())}")
    events = df["pump_event"][df["temp_basal_percent"].isna()].dropna()
    print(f"  pump events={dict(Counter(events))}")
    print(f"  insulin_1-3 non-null={[int(df[c].notna().sum()) for c in ('insulin_1', 'insulin_2', 'insulin_3')]}")


def summarize_dexcom(path):
    df = read_dexcom(path)
    egv = df[df["event_type"] == "egv"]
    print(f"  rows={len(df)} events={dict(Counter(df['event_type']))}")
    print(f"  glucose={int(egv['glucose'].notna().sum())} out-of-range flags="
          f"{dict(Counter(egv['glucose_flag'].dropna()))} range={egv['timestamp'].min()} -> "
          f"{egv['timestamp'].max()} median step={egv['timestamp'].diff().median()} | "
          f"duplicate timestamps={int(egv['timestamp'].duplicated().sum())}")
    ins = df[df["event_type"] == "insulin"]
    print(f"  insulin by subtype={dict(Counter(ins['event_subtype']))} "
          f"carbs e.g. {df.loc[df['event_type'] == 'carbs', 'carbs'].unique()[:10].tolist()}")


for pdir in sorted(RAW.glob("HUPA*P")):
    print(f"\n=== {pdir.name} ===")
    subs = sorted(p.name for p in pdir.iterdir() if p.is_dir())
    pump = [s for s in subs if "pump" in s]
    print("subfolders:", subs, "| pump:", pump or "NONE")

    for kind in ("cals", "heart", "steps", "sleep"):
        files = list((pdir / "fitbit").glob(f"*_{kind}_*.csv"))
        if kind == "sleep":
            files = [f for f in files if "summary" not in f.name]
        print(f"fitbit {kind}: files={len(files)} range={date_range_from_names(files)[:2]}")

    for libre in (pdir / "free_style_sensor").glob("*.csv"):
        try:
            df, info = read_libre(libre)
            t = df["timestamp"]
            print(f"libre: {libre.name}")
            print(f"  schema={info['schema']} sep={info['sep']!r} header_line={info['header_line']} "
                  f"rows={len(df)} unparsed timestamps={int(t.isna().sum())}")
            print(f"  range={t.min()} -> {t.max()} | file range={date_range_from_names([libre])[:2]}")
            print("  record types:", {int(k): v for k, v in
                                      sorted(Counter(df["record_type"].dropna()).items())})
            ids = (f"IDs repeated: {int(df['record_id'].duplicated().sum())} | "
                   if "record_id" in df else "")
            print(f"  {ids}rows out of time order: {int((t.diff() < pd.Timedelta(0)).sum())} | "
                  f"duplicate rows: {int(df.duplicated().sum())}")
            print("  non-null:", {c: int(df[c].notna().sum()) for c in
                                  ("glucose_historic", "glucose_scan", "rapid_insulin",
                                   "long_insulin", "carbs_g", "carbs_servings") if c in df})
        except Exception as e:
            print("libre: FAILED", libre.name, e)

    for sub in pump:
        for f in (pdir / sub).glob("*.csv"):
            print(f"{sub}: {f.name}")
            try:
                (summarize_medtronic if "medtronic" in sub else summarize_roche)(f)
            except Exception as e:
                print("  FAILED:", e)

    for f in sorted((pdir / "dexcom").glob("*.csv")):
        print(f"dexcom: {f.name}")
        try:
            summarize_dexcom(f)
        except Exception as e:
            print("  FAILED:", e)