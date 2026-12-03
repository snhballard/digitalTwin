import json

import pytest

from replayer.launcher import Launcher, patients, publisher_args

KNOWN = {"HUPA0004P", "HUPA0007P"}


class Child:
    """Stands in for a subprocess: poll() is None while running, else the exit code."""

    def __init__(self):
        self.code = None

    def poll(self):
        return self.code


def test_patients_lists_event_tables_with_trained_until(tmp_path):
    events, models = tmp_path / "events", tmp_path / "models"
    events.mkdir(), models.mkdir()
    for p in ("HUPA0007P", "HUPA0009P"):
        (events / f"{p}.csv").write_text("timestamp\n")
    (events / "notes.csv").write_text("")
    (models / "HUPA0007P.json").write_text(json.dumps({"trained_until": "2018-09-28T23:34:54"}))
    assert patients(events, models) == [
        {"patient": "HUPA0007P", "trained_until": "2018-09-28T23:34:54"},
        {"patient": "HUPA0009P", "trained_until": None}]


def test_publisher_args_from_a_full_request():
    request = {"patient": "HUPA0007P", "speed": 3600, "start": "2018-09-28T23:34:54", "end": None}
    assert publisher_args(request, KNOWN) == [
        "HUPA0007P", "--speed", "3600", "--start", "2018-09-28T23:34:54"]
    assert publisher_args({"patient": "HUPA0004P"}, KNOWN) == ["HUPA0004P"]


@pytest.mark.parametrize("request_", [
    "HUPA0007P",                                          # not an object
    {"patient": "HUPA0001P"},                             # no event table
    {"patient": "../../etc/passwd"},                      # only known IDs reach the publisher
    {"patient": "HUPA0007P", "speed": 0},
    {"patient": "HUPA0007P", "speed": "fast"},
    {"patient": "HUPA0007P", "speed": True},
    {"patient": "HUPA0007P", "start": "yesterday-ish"},
    {"patient": "HUPA0007P", "start": 1538170000},
    {"patient": "HUPA0007P", "end": ""},
])
def test_invalid_requests_are_refused(request_):
    with pytest.raises(ValueError):
        publisher_args(request_, KNOWN)


def test_a_patient_that_is_replaying_is_not_started_again():
    started = []
    launcher = Launcher(KNOWN, lambda args: started.append(args) or Child())
    launcher.start({"patient": "HUPA0007P"})
    with pytest.raises(ValueError, match="already replaying"):
        launcher.start({"patient": "HUPA0007P"})     # its process is still running
    launcher.start({"patient": "HUPA0004P"})         # other patients can replay at the same time
    assert [a[0] for a in started] == ["HUPA0007P", "HUPA0004P"]


def test_the_status_topic_covers_replays_started_elsewhere():
    launcher = Launcher(KNOWN, lambda args: Child())
    launcher.on_status("HUPA0007P", "paused")         # e.g. started from a terminal
    with pytest.raises(ValueError):
        launcher.start({"patient": "HUPA0007P"})
    launcher.on_status("HUPA0007P", "finished")
    launcher.start({"patient": "HUPA0007P"})


def test_reap_reports_failed_publishers_and_frees_the_patient():
    children = []
    launcher = Launcher(KNOWN, lambda args: children.append(Child()) or children[-1])
    launcher.start({"patient": "HUPA0007P"})
    launcher.start({"patient": "HUPA0004P"})
    assert launcher.reap() == []
    children[0].code, children[1].code = 1, 0
    assert launcher.reap() == ["HUPA0007P"]
    assert launcher.reap() == []
    launcher.start({"patient": "HUPA0007P"})         # can be started again
