import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from motorlab import server
from motorlab.workbench import WorkbenchRunner


def test_stream_resume_and_viewer_lease(tmp_path, monkeypatch):
    r = WorkbenchRunner(tmp_path)
    monkeypatch.setattr(server, "runner", r)
    r.owner = "operator-001"
    r.run_id = "DEMO-test"
    r.samples = [[i, i/1000, 1, 0, 1] for i in range(600)]
    with TestClient(server.app) as c:
        with pytest.raises(WebSocketDisconnect):
            with c.websocket_connect("/api/live", headers={"Origin":"https://foreign.invalid"}):
                pass
        headers = {"Origin":"http://testserver"}
        with c.websocket_connect("/api/live", headers=headers) as ws:
            ws.send_json({"client":"viewer-000"})
            batch = ws.receive_json()
            assert len(batch["rows"]) == 512
            assert r.last_seen == 0
        with c.websocket_connect("/api/live", headers=headers) as ws:
            ws.send_json({"client":r.owner, "run":batch["run"], "after":511})
            tail = ws.receive_json()
            assert batch["rows"] + tail["rows"] == r.samples
            assert r.last_seen > 0
            ws.send_json({"client":r.owner, "run":"old", "after":599})
            assert ws.receive_json()["start"] == 0


def test_hardware_stream_uses_pulses_and_seconds(bench_stream):
    r = bench_stream
    frame,_ = server.live_frame("viewer-000",None,-1,None)
    assert frame["rows"] == [[0,0.0,100,110,-10],[1,0.001,101,107,-6]]
    assert frame["last"][8] == 3


@pytest.fixture
def bench_stream(tmp_path, monkeypatch):
    from motorlab.hardware import Hardware
    monkeypatch.setenv("MOTORLAB_DEVICE_PROFILE","profiles/tlc57e.json")
    r = WorkbenchRunner(tmp_path)
    r.backend = "igh"
    r.setup_complete = True
    r.hw = Hardware()
    r.hw.run_id = "IGH-test"
    r.hw.rows = [(0,0,100,110,0,39,8,0,3,0),(1,1000000,101,107,0,39,8,0,3,0)]
    monkeypatch.setattr(server,"runner",r)
    return r


def test_socket_appears_and_disappears_while_waiting_for_ok(bench_stream, monkeypatch):
    r = bench_stream
    r.hw.run_id = None
    r.hw.rows = []
    revision = r.revision
    key = None
    for available in (False, True, False):
        monkeypatch.setattr("pathlib.Path.is_socket", lambda path: available)
        frame, key = server.live_frame("operator-001", None, -1, key)
        state = frame["state"]
        assert state["hardware_state"] == "SETUP" and state["revision"] == revision
        assert bool(state["hardware"]["problem"]) == (not available)
        assert state["hardware"]["socket_path"].endswith("control.sock")
        assert not frame["running"] and not state["acknowledgements"]
        unchanged, _ = server.live_frame("operator-001", None, -1, key)
        assert "state" not in unchanged
