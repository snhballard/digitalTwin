"""Parse a HUPA-UCM Medtronic CareLink export into one table with snake_case columns.

A file is a metadata preamble followed by one or more sections, each with its own header
row (`Index;Date;Time;...`, identical 47 columns everywhere) and usually preceded by a
marker row such as `-------;Paradigm Veo - 754;Pump;;-------`. The `section` column holds
the marker's label (`Pump`, `Sensor`) or `unmarked`.

Rows are returned in file order (newest first) without deduplication. Note that 640G pumps
write each bolus twice (programmed row with empty `bolus_volume_delivered`, then the delivered
row); see data/README.md.
"""
import io
import re
from pathlib import Path

import pandas as pd

NUMERIC = [
    "bg_reading", "basal_rate", "temp_basal_amount", "bolus_volume_selected",
    "bolus_volume_delivered", "prime_volume_delivered", "bwz_estimate", "bwz_target_high_bg",
    "bwz_target_low_bg", "bwz_carb_ratio", "bwz_insulin_sensitivity", "bwz_carb_input",
    "bwz_bg_input", "bwz_correction_estimate", "bwz_food_estimate", "bwz_active_insulin",
    "sensor_calibration_bg", "sensor_glucose", "isig_value", "bolus_number",
    "bwz_unabsorbed_insulin_total", "final_bolus_estimate", "insulin_action_curve_time",
]
DURATIONS = ["temp_basal_duration", "bolus_duration"]
DATE_FORMATS = ("%d/%m/%Y", "%Y/%m/%d", "%d/%m/%y")


def snake(name):
    name = re.sub(r"\(.*?\)", "", name).strip().lower()
    return re.sub(r"[^a-z0-9]+", "_", name).strip("_")


def parse_datetime(s, with_seconds=True):
    s = s.fillna("").str.strip()
    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    for fmt in DATE_FORMATS:
        for t in (("%H:%M:%S", "%H:%M") if with_seconds else ("%H:%M", "%H:%M:%S")):
            out = out.fillna(pd.to_datetime(s, format=f"{fmt} {t}", errors="coerce"))
    return out


def read_medtronic(path):
    """Return (df, info). info has 'devices', 'export_start', 'export_end' and 'sections'."""
    lines = Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    headers = [i for i, line in enumerate(lines) if line.startswith("Index;")]
    boundaries = headers[1:] + [len(lines)]

    frames, sections = [], []
    for start, end in zip(headers, boundaries):
        marker = lines[start - 1].split(";")
        section = marker[2].strip() if marker[0].startswith("-------") else "unmarked"
        body = [line for line in lines[start + 1:end] if not line.startswith("-------")]
        names = [snake(c) for c in lines[start].split(";")]
        df = pd.read_csv(io.StringIO("\n".join(body)), sep=";", header=None, names=names,
                         dtype=str, keep_default_na=False, na_values=[""])
        df = df.dropna(how="all")
        df.insert(0, "section", section)
        frames.append(df)
        sections.append((section, len(df)))
    df = pd.concat(frames, ignore_index=True)

    df.insert(1, "timestamp", parse_datetime(df["date"] + " " + df["time"]))
    df["new_device_time"] = parse_datetime(df["new_device_time"], with_seconds=False)
    for col in NUMERIC:
        df[col] = pd.to_numeric(df[col].str.strip(), errors="coerce")
    for col in DURATIONS:
        df[col] = pd.to_timedelta(df[col].str.strip(), errors="coerce")

    # The metadata row is not aligned with its header row in every file, so match by pattern
    window = re.findall(r"\d{1,4}/\d{1,2}/\d{2,4} \d{1,2}:\d{2}", lines[1])
    window = parse_datetime(pd.Series(window), with_seconds=False).tolist() + [pd.NaT, pd.NaT]
    meta = lines[0].split(";")
    devices = [d.strip() for d in meta[meta.index("Device") + 1:] if d.strip()]
    return df, {"devices": devices, "export_start": window[0], "export_end": window[1],
                "sections": sections}
