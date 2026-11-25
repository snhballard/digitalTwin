import json

import pandas as pd
import pytest

from replayer.publisher import make_message, select
from replayer.replay import run
from twin.service import Twin


def events():
    t = pd.to_datetime
    return pd.DataFrame({
        "timestamp": t(["2018-07-12 12:00", "2018-07-12 12:55", "2018-07-12 13:00",
                        "2018-07-12 13:05", "2018-07-12 13:20", "2018-07-12 13:21",
                        "2018-07-12 12:45", "2018-07-12 13:40", "2018-07-12 13:15"]),
        "available_at": t(["2018-07-12 12:00", "2018-07-12 12:55", "2018-07-12 13:00",
                           "2018-07-12 13:05", "2018-07-12 13:20", "2018-07-12 13:21",
                           "2018-07-12 13:25", "2018-07-12 13:40", "2018-07-12 13:45"]),
        "signal": ["basal_rate", "carbs", "bolus", "bolus", "pump_suspend", "heart_rate",
                   "glucose", "pump_resume", "glucose"],
        "value": [0.9, 60.0, 4.0, 3.0, float("nan"), 80.0, 150.0, float("nan"), 170.0],
        "unit": ["U/h", "g", "U", "U", pd.NA, "bpm", "mg/dL", pd.NA, "mg/dL"],
        "source": ["roche"] * 5 + ["fitbit", "libre", "roche", "libre"],
        "detail": [pd.NA, pd.NA, "Std", "Square over 0 days 01:00:00", "Parada", pd.NA,
                   pd.NA, "Arranque", pd.NA],
    })


def payloads(ev, patient="P"):
    return [make_message(patient, n, row)[1] for n, row in enumerate(ev.itertuples(index=False), 1)]


def test_state_through_the_broker_equals_the_in_process_replay():
    ev, _ = select(events())
    expected = list(run(ev))
    twin, got = Twin(), []
    for p in payloads(ev):
        out = twin.handle(p)
        if out:
            assert out[0] == "twin/P/state"
            got.append(json.loads(out[1]))
    assert len(got) == len(expected) == 2
    for g, e in zip(got, expected):
        assert g["time"] == e["time"].isoformat()
        assert g["suspended"] == e["suspended"]
        for k in ("glucose", "glucose_age_min", "iob", "iob_bolus", "iob_basal", "iob_long",
                  "cob", "basal_rate"):
            if e[k] is None:
                assert g[k] is None
            else:
                assert g[k] == pytest.approx(e[k], abs=1e-9)


def test_new_run_resets_the_state():
    ev, _ = select(events())
    twin = Twin()
    for p in payloads(ev):
        twin.handle(p)
    fresh = {"patient": "P", "signal": "glucose", "seq": 1, "timestamp": "2018-07-12T18:00:00",
             "available_at": "2018-07-12T18:00:00", "value": 100.0, "unit": "mg/dL",
             "source": "libre", "detail": None}
    snap = json.loads(twin.handle(json.dumps(fresh))[1])
    assert snap["iob"] == 0 and snap["cob"] == 0 and snap["glucose"] == 100.0


def test_gaps_and_garbage_are_logged_not_fatal():
    log = []
    twin = Twin(log=log.append)
    base = {"patient": "P", "signal": "carbs", "timestamp": "2018-07-12T12:00:00",
            "available_at": "2018-07-12T12:00:00", "value": 10.0, "unit": "g",
            "source": "roche", "detail": None}
    twin.handle(json.dumps({**base, "seq": 1}))
    twin.handle(json.dumps({**base, "seq": 3}))      # message 2 was lost
    assert twin.patients["P"]["gaps"] == 1
    assert twin.handle(b"not json") is None
    assert len(log) == 2


def test_patients_do_not_mix():
    twin = Twin()
    for patient, grams in (("A", 60.0), ("B", 0.0)):
        twin.handle(json.dumps({"patient": patient, "signal": "carbs", "seq": 1,
                                "timestamp": "2018-07-12T12:00:00", "available_at": "2018-07-12T12:00:00",
                                "value": grams, "unit": "g", "source": "x", "detail": None}))
    out = {}
    for patient in "AB":
        topic, body = twin.handle(json.dumps({"patient": patient, "signal": "glucose", "seq": 2,
                                              "timestamp": "2018-07-12T12:10:00",
                                              "available_at": "2018-07-12T12:10:00",
                                              "value": 100.0, "unit": "mg/dL", "source": "libre",
                                              "detail": None}))
        out[patient] = json.loads(body)["cob"]
    assert out["A"] > 40 and out["B"] == 0