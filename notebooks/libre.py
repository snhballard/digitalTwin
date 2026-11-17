"""Parse any HUPA-UCM FreeStyle Libre export into one table with canonical column names.

The exports come in several variants: tab, `;` or `,` separated; CR, CRLF or LF line
endings; 0-2 preamble lines before the header; old (2018-2020, `ID;Hora;...`) or LibreView
(2020+, `Dispositivo;...;Sello de tiempo del dispositivo;...`) headers; decimal commas
(quoted in the `,` files); and three day-first timestamp formats.

Rows are returned in file order (not sorted) and without deduplication.
"""
import io
from pathlib import Path

import pandas as pd

COLUMNS = {
    "ID": "record_id",
    "Dispositivo": "device",
    "Número de serial": "serial",
    "Hora": "timestamp",
    "Sello de tiempo del dispositivo": "timestamp",
    "Tipo de registro": "record_type",
    "Histórico glucosa (mg/dL)": "glucose_historic",
    "Historial de glucosa mg/dL": "glucose_historic",
    "Glucosa leída (mg/dL)": "glucose_scan",
    "Escaneo de glucosa mg/dL": "glucose_scan",
    "Insulina de acción rápida sin valor numérico": "rapid_insulin_flag",
    "Insulina de acción rápida no numérica": "rapid_insulin_flag",
    "Insulina de acción rápida (unidades)": "rapid_insulin",
    "Alimentos sin valor numérico": "food_flag",
    "Alimento no numérico": "food_flag",
    "Carbohidratos (gramos)": "carbs_g",
    "Carbohidratos (raciones)": "carbs_servings",
    "Carbohidratos (porciones)": "carbs_servings",
    "Insulina de acción lenta sin valor numérico": "long_insulin_flag",
    "Insulina de acción larga no numérica": "long_insulin_flag",
    "Insulina de acción lenta (unidades)": "long_insulin",
    "Insulina de acción larga (unidades)": "long_insulin",
    "Notas": "notes",
    "Glucosa de la tira (mg/dL)": "glucose_strip",
    "Tira reactiva para glucosa mg/dL": "glucose_strip",
    "Cetonas (mmol/L)": "ketones",
    "Cuerpos cetónicos mmol/L": "ketones",
    "Insulina comida (unidades)": "meal_insulin",
    "Comida e insulina (unidades)": "meal_insulin",
    "Insulina corrección (unidades)": "correction_insulin",
    "Insulina de corrección (unidades)": "correction_insulin",
    "Insulina cambio usuario (unidades)": "user_change_insulin",
    "Insulina del cambio de usuario (unidades)": "user_change_insulin",
    "Hora anterior": "time_previous",
    "Hora actualizada": "time_updated",
}
NUMERIC = [
    "record_type", "glucose_historic", "glucose_scan", "rapid_insulin_flag", "rapid_insulin",
    "food_flag", "carbs_g", "carbs_servings", "long_insulin_flag", "long_insulin",
    "glucose_strip", "ketones", "meal_insulin", "correction_insulin", "user_change_insulin",
]
TIMES = ["timestamp", "time_previous", "time_updated"]
TIME_FORMATS = ("%Y/%m/%d %H:%M", "%d/%m/%y %H:%M", "%d-%m-%Y %H:%M")


def parse_time(s):
    s = s.str.strip()
    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    for fmt in TIME_FORMATS:
        out = out.fillna(pd.to_datetime(s, format=fmt, errors="coerce"))
    return out


def read_libre(path):
    """Return (df, info). info has the detected 'sep', 'header_line' and 'schema'."""
    # Universal-newline read handles the CR-only files
    lines = Path(path).read_text(encoding="utf-8-sig", errors="replace").splitlines()
    header_line = next(i for i, line in enumerate(lines[:10]) if "Tipo de registro" in line)
    header = lines[header_line]
    sep = max(("\t", ";", ","), key=header.count)

    body = lines[header_line + 1:]
    # Some files have more trailing separators on data rows than on the header
    width = max([header.count(sep) + 1] + [line.count(sep) + 1 for line in body])
    names = [c.strip() for c in header.split(sep)]
    names += [""] * (width - len(names))
    names = [COLUMNS.get(c, c) or f"_unnamed_{i}" for i, c in enumerate(names)]
    df = pd.read_csv(io.StringIO("\n".join(body)), sep=sep, header=None, names=names,
                     dtype=str, keep_default_na=False, na_values=[""])
    # Unnamed trailing columns: drop when empty, keep otherwise so nothing is lost silently
    unknown = [c for c in df.columns if c not in COLUMNS.values()]
    df = df.drop(columns=[c for c in unknown if df[c].isna().all()])
    df = df.dropna(how="all").reset_index(drop=True)

    for col in NUMERIC:
        if col in df:
            df[col] = pd.to_numeric(df[col].str.strip().str.replace(",", ".", regex=False),
                                    errors="coerce")
    df["record_type"] = df["record_type"].astype("Int64")
    for col in TIMES:
        if col in df:
            df[col] = parse_time(df[col].fillna(""))

    schema = "libreview" if "Sello de tiempo del dispositivo" in header else "legacy"
    return df, {"sep": sep, "header_line": header_line, "schema": schema}
