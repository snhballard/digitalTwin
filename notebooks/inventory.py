"""Inventory of the raw HUPA-UCM data. Run from the repo root:
    python notebooks/inventory.py > data/inventory.txt
Answers the open TODOs in data/README.md in one go.
"""
import re
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

# Usage: python notebooks/inventory.py [path/to/data/raw]
# Default: data/raw relative to the repo root (the parent of this script's folder).
RAW = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / "data" / "raw"
if not RAW.is_dir() or not list(RAW.glob("HUPA*P")):
    sys.exit(f"No HUPA*P folders found in {RAW.resolve()}. Pass the path to data/raw as an argument.")
print(f"Scanning {RAW.resolve()}", flush=True)


def date_range_from_names(files):
    dates = sorted(
        m.group(0) for f in files if (m := re.search(r"\d{4}-\d{2}-\d{2}", f.name))
    )
    return (dates[0], dates[-1], len(set(dates))) if dates else (None, None, 0)


def read_libre(path):
    # The first line may be a patient label rather than the header
    with open(path, encoding="utf-8-sig", errors="replace") as fh:
        first = fh.readline()
    skip = 0 if "Hora" in first else 1
    df = pd.read_csv(path, sep="\t", skiprows=skip, decimal=",",
                     encoding="utf-8-sig", encoding_errors="replace")
    return df, skip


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
            df, skip = read_libre(libre)
            t = pd.to_datetime(df["Hora"], format="%Y/%m/%d %H:%M", errors="coerce")
            print(f"libre: header_skip={skip} rows={len(df)} "
                  f"range={t.min()} -> {t.max()} | file range={date_range_from_names([libre])[:2]}")
            print("  record types:", dict(Counter(df["Tipo de registro"])))
            print("  IDs repeated:", int(df["ID"].duplicated().sum()),
                  "| rows out of time order:", int((t.diff() < pd.Timedelta(0)).sum()))
        except Exception as e:
            print("libre: FAILED", libre.name, e)

    for sub in pump:
        for f in (pdir / sub).glob("*.csv"):
            print(f"{sub}: {f.name}")
            try:
                sep = ";" if "roche" in sub else None
                df = pd.read_csv(f, sep=sep, engine="python", encoding="utf-8-sig",
                                 encoding_errors="replace")
                print("  columns:", list(df.columns))
                print("  rows:", len(df))
                if "Eventos S.I." in df:
                    print("  Eventos S.I.:", dict(Counter(df["Eventos S.I."].dropna())))
                if "Tipo de Bolo" in df:
                    print("  Tipo de Bolo:", dict(Counter(df["Tipo de Bolo"].dropna())))
                for col in ("Pre&Post", "Insulina 1", "Insulina 2", "Insulina 3"):
                    if col in df:
                        print(f"  {col} non-null:", int(df[col].notna().sum()),
                              "e.g.", list(df[col].dropna().unique()[:3]))
                if "Hidratos de Carbono" in df:
                    print("  carbs non-null:", int(df["Hidratos de Carbono"].notna().sum()),
                          "e.g.", list(df["Hidratos de Carbono"].dropna().unique()[:8]))
            except Exception as e:
                print("  FAILED:", e)