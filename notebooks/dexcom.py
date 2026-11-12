"""Parse the HUPA-UCM Dexcom Clarity export (HUPA0027P only) into one table.

Quoted, `;`-separated, Spanish headers, ISO timestamps, decimal comma. The first rows are
patient/device/alert-setting records without a timestamp. Glucose readings outside the
sensor range are the text `Nivel alto` (high) / `Nivel bajo` (low); `glucose` is NaN for
them and `glucose_flag` holds the text.
"""
import pandas as pd

COLUMNS = {
    "Índice": "index",
    "Marca temporal (AAAA-MM-DDThh:mm:ss)": "timestamp",
    "Tipo de evento": "event_type",
    "Subtipo de evento": "event_subtype",
    "Información del paciente": "patient_info",
    "Información del dispositivo": "device_info",
    "Identificación del dispositivo de origen": "source_device",
    "Nivel de glucosa (mg/dl)": "glucose",
    "Nivel de insulina (u)": "insulin",
    "Nivel de carbohidratos (gramos)": "carbs",
    "Duración (hh:mm:ss)": "duration",
    "Velocidad de cambio de la glucosa (mg/dl/min)": "glucose_rate",
    "Hora del transmisor (Long Integer)": "transmitter_time",
    "Identificación del transmisor": "transmitter_id",
}
EVENT_TYPES = {
    "Niveles estimados de glucosa": "egv",
    "Insulina": "insulin",
    "Carbohidratos": "carbs",
    "Calibración": "calibration",
    "Ejercicio": "exercise",
    "Salud": "health",
    "Alerta": "alert",
    "Dispositivo": "device",
    "Nombre": "first_name",
    "Apellido": "last_name",
}


def read_dexcom(path):
    df = pd.read_csv(path, sep=";", dtype=str, encoding="utf-8-sig")
    df = df.rename(columns=COLUMNS)
    df["event_type"] = df["event_type"].map(EVENT_TYPES).fillna(df["event_type"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], format="%Y-%m-%dT%H:%M:%S",
                                     errors="coerce")
    df.insert(df.columns.get_loc("glucose") + 1, "glucose_flag",
              df["glucose"].where(pd.to_numeric(df["glucose"], errors="coerce").isna()))
    for col in ("glucose", "insulin", "carbs", "glucose_rate", "transmitter_time"):
        df[col] = pd.to_numeric(df[col].str.replace(",", ".", regex=False), errors="coerce")
    df["duration"] = pd.to_timedelta(df["duration"], errors="coerce")
    return df
