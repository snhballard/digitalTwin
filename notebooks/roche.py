"""Parse a HUPA-UCM Roche (Accu-Chek) pump/glucometer export into one table.

Semicolon-separated, Spanish headers, `dd/MM/yyyy` + `H:mm` in separate columns, decimal
point. The first column is `Nombre` in some exports and absent in others, so columns are
matched by name. Rows are returned in file order, which is newest-first in some exports and
oldest-first in others; daily-total rows have a date but no time (`timestamp` is NaT).
"""
from pathlib import Path
import io

import pandas as pd

COLUMNS = {
    "Nombre": "patient",
    "NHC": "nhc",
    "Fecha": "date",
    "Hora": "time",
    "Hito": "milestone",
    "Glucemia": "bg_reading",
    "Unidad Glucemia": "bg_unit",
    "Pre&Post": "meal_relation",
    "Hidratos de Carbono": "carbs_g",
    "Insulina 1": "insulin_1",
    "Insulina 2": "insulin_2",
    "Insulina 3": "insulin_3",
    "Tipo de Bolo": "bolus_type",
    "Unidades": "bolus_units",
    "Dosis Basal (UI/H)": "basal_rate",
    "Perfil": "basal_profile",
    "Total Bolo": "daily_bolus_total",
    "Total Basal y Bolo": "daily_total",
    "Eventos S.I.": "pump_event",
    "Evento": "event_code",
    "Comentarios": "comment",
}
NUMERIC = ["bg_reading", "carbs_g", "insulin_1", "insulin_2", "insulin_3", "bolus_units",
           "basal_rate", "basal_profile", "daily_bolus_total", "daily_total"]
NO_TEXT = "no text available: null  idioma: es"


def read_roche(path):
    text = Path(path).read_text(encoding="utf-8-sig", errors="replace")
    df = pd.read_csv(io.StringIO(text), sep=";", dtype=str, keep_default_na=False,
                     na_values=[""])
    df.columns = [c.strip() for c in df.columns]
    df = df.rename(columns=COLUMNS)
    df = df.dropna(how="all").reset_index(drop=True)

    for col in ("pump_event", "event_code", "comment"):
        df[col] = df[col].str.replace(NO_TEXT, "", regex=False).str.strip().replace("", pd.NA)
    for col in NUMERIC:
        df[col] = pd.to_numeric(df[col].str.strip(), errors="coerce")
    # A bare number in the event column is the active temporary basal rate, in percent
    df.insert(df.columns.get_loc("pump_event") + 1, "temp_basal_percent",
              pd.to_numeric(df["pump_event"], errors="coerce"))

    date = df["date"].str.strip()
    df.insert(0, "timestamp", pd.to_datetime(date + " " + df["time"].fillna("").str.strip(),
                                             format="%d/%m/%Y %H:%M", errors="coerce"))
    df["date"] = pd.to_datetime(date, format="%d/%m/%Y", errors="coerce")
    return df
