import csv
import json
import math
import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from motorlab.runner import DemoRunner, Conflict
from motorlab.demo import TESTS, simulate, analyze
from motorlab import server


def command(r, action, **extra):
    return r.action("operator-001", action, dict(revision=r.revision, **extra))


def ready(r):
    for step in range(4):
        command(r, "confirm", step=step)


def finish(r):
    r.started -= r.config["duration_s"]
    r.tick()


def test_confirmation_gate_order_stale_and_changes(tmp_path):
    r = DemoRunner(tmp_path)
    with pytest.raises(Conflict):
        command(r, "start")
    with pytest.raises(Conflict):
        command(r, "confirm", step=2)
    ready(r)
    old = r.revision
    command(r, "configure", config={**r.config, "target": 0.4})
    assert r.acks == [] and r.state == "SETUP"
    with pytest.raises(Conflict):
        r.action("operator-001", "start", dict(revision=old))
    with pytest.raises(Conflict):
        command(r, "start")


def test_six_runs_next_never_starts_csv_json_and_hashes(tmp_path):
    import hashlib
    r = DemoRunner(tmp_path)
    for index in range(6):
        assert r.state == "SETUP" and not r.acks and r.run_id is None
        ready(r)
        command(r, "start")
        with pytest.raises(Conflict):
            command(r, "start")
        with pytest.raises(Conflict):
            command(r, "next")
        finish(r)
        assert r.state == "RESULT"
        folder = tmp_path / r.run_id
        result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
        with (folder / "samples.csv").open(encoding="utf-8", newline="") as f:
            rows = list(csv.DictReader(f))
        assert len(rows) == 4000 == result["quality"]["sample_count"]
        assert [int(row["seq"]) for row in rows] == list(range(4000))
        assert float(rows[-1]["time_s"]) == 3.999
        manifest = json.loads((folder / "manifest.json").read_text())
        assert all(hashlib.sha256((folder / name).read_bytes()).hexdigest() == digest for name, digest in manifest["sha256"].items())
        assert len(result["confirmations"]) == 4 and result["simulated"]
        command(r, "next")
    assert r.state == "COMPLETE" and len(r.history) == 6


@pytest.mark.parametrize("action", ["stop", "fault"])
def test_abort_cannot_advance_and_retry_has_new_run(tmp_path, action):
    r = DemoRunner(tmp_path)
    ready(r)
    command(r, "start")
    run_id = r.run_id
    r.started -= 0.5
    command(r, action)
    assert r.state == "ABORTED" and not r.result["quality"]["valid"]
    assert 400 < len(r.samples) < 1000
    with pytest.raises(Conflict):
        command(r, "next")
    command(r, "retry")
    assert not r.acks
    ready(r)
    command(r, "start")
    assert r.run_id != run_id


def test_owner_disconnect_and_viewer_cannot_keep_alive(tmp_path):
    r = DemoRunner(tmp_path)
    ready(r)
    command(r, "start")
    with pytest.raises(Conflict):
        r.action("other-viewer", "stop", dict(revision=r.revision))
    r.last_seen -= 6
    r.snapshot("other-viewer")
    r.tick()
    assert r.state == "ABORTED"


def test_storage_failure_and_retry(tmp_path):
    r = DemoRunner(tmp_path)
    ready(r)
    command(r, "start")
    with patch("motorlab.runner.write_json", side_effect=OSError("disk full")):
        finish(r)
    assert r.state == "SAVE_FAILED" and len(r.samples) == 4000
    with pytest.raises(Conflict):
        command(r, "next")
    command(r, "resave")
    assert r.state == "RESULT" and len(r.history) == 1


def test_known_step_metrics_and_zero_delta():
    config = dict(target=0.5, duration_s=4, mass_g=46.8, radius_mm=40)
    samples = simulate(TESTS[1], config)
    metrics = {m["key"]: m for m in analyze(samples, TESTS[1], True)}
    # First-order 10–90% response is tau * ln(9). Allow 5 ms for ripple + 1 ms quantization.
    assert abs(metrics["rise_time"]["value"] - .11 * math.log(9)) < .005
    metrics = analyze(simulate(TESTS[1], {**config, "target": 0}), TESTS[1], True)
    assert next(m for m in metrics if m["key"] == "rise_time")["value"] is None


def test_api_rejects_invalid_config_origin_hardware_and_traversal(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "runner", DemoRunner(tmp_path))
    with TestClient(server.app) as c:
        h = {"X-MotorLab-Client": "operator-001"}
        rev = c.get("/api/state", headers=h).json()["revision"]
        assert c.get("/api/state").status_code == 403
        assert c.get("/api/state", headers={**h, "Origin": "https://evil.example"}).status_code == 403
        assert c.post("/api/actions/configure", headers=h, json=dict(revision=rev, config=dict(target=99, duration_s=4, mass_g=46.8, radius_mm=40))).status_code == 422
        assert c.post("/api/actions/arm_hardware", headers=h, json=dict(revision=rev)).status_code == 409
        assert c.get("/api/runs/not-a-run/result.json").status_code == 404
        assert c.get("/vendor/plotly.min.js").status_code == 200
