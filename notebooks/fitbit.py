"""Parse a HUPA-UCM patient's Fitbit folder into one table per signal.

Calories, steps and heart rate files hold only the time of day; the date comes from the
file name. Calories and steps always have 1440 one-minute rows per day, so minutes when the
watch was not worn appear as 0 steps / resting calories, not as gaps. Sleep files carry a
full ISO datetime per stage segment; per-night/nap `_summary` files are not read.
"""
import re
from pathlib import Path

import pandas as pd

DATE = re.compile(r"_(\d{4}-\d{2}-\d{2})")


def _daily(folder, kind, time_col, value_col):
    frames = []
    for f in sorted(Path(folder).glob(f"*_{kind}_*.csv")):
        try:
            df = pd.read_csv(f, dtype=str)
        except pd.errors.EmptyDataError:
            continue
        if df.empty:
            continue
        day = DATE.search(f.name).group(1)
        frames.append(pd.DataFrame({
            "timestamp": pd.to_datetime(day + " " + df[time_col].str.strip(),
                                        format="%Y-%m-%d %H:%M:%S"),
            "value": pd.to_numeric(df[value_col], errors="coerce"),
        }))
    return (pd.concat(frames, ignore_index=True) if frames
            else pd.DataFrame({"timestamp": pd.Series(dtype="datetime64[ns]"), "value": []}))


def read_sleep(folder):
    frames = []
    for f in sorted(Path(folder).glob("*_sleep_*.csv")):
        if f.name.endswith("_summary.csv"):
            continue
        df = pd.read_csv(f, dtype=str)
        frames.append(pd.DataFrame({
            "timestamp": pd.to_datetime(df["dateTime"], format="%Y-%m-%dT%H:%M:%S.%f"),
            "duration": pd.to_timedelta(pd.to_numeric(df["Duration"]), unit="s"),
            "state": df["State"].str.strip(),
            "kind": "nap" if "_nap_" in f.name else "night",
        }))
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(
        columns=["timestamp", "duration", "state", "kind"])


def read_fitbit(folder):
    """Return {'steps', 'calories', 'heart_rate', 'sleep'} -> DataFrame, plus the file days."""
    folder = Path(folder)
    days = sorted({DATE.search(f.name).group(1) for f in folder.glob("*.csv")})
    return {
        "steps": _daily(folder, "steps", "dateTime", "value"),
        "calories": _daily(folder, "cals", "dateTime", "value"),
        "heart_rate": _daily(folder, "heart", "Time", "Heart Rate"),
        "sleep": read_sleep(folder),
    }, days
