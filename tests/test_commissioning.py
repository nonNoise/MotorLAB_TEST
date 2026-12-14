import json
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from motorlab import commissioning, server
from motorlab.workbench import WorkbenchRunner
from motorlab.runner import Conflict


RAW = """=== Master 0, Slave 0 ===
Device: Main
State: PREOP
Flag: +
Identity:
  Vendor Id:       0x00000a79
  Product code:    0x00003000
  Revision number: 0x00000001
  Serial number:   0x00000004
"""  # ESI identity with a fictional serial number.


def act(r, name, **extra):
    return r.action("operator-001", name, dict(revision=r.revision, **extra))


@patch("motorlab.workbench.igh_availability", return_value=dict(available=True, reason="test"))
def test_gate_and_switch_reset(availability, tmp_path, monkeypatch):
    monkeypatch.setenv("MOTORLAB_DEVICE_PROFILE","profiles/tlc57e.json")
    r = WorkbenchRunner(tmp_path)
    assert r.snapshot("operator-001")["state"] == "COMMISSIONING"
    for name in ("confirm", "start", "next"):
        with pytest.raises(Conflict):
            act(r, name, step=0)
    act(r, "setup_confirm")
    assert r.setup_complete
    for step in range(4):
        act(r, "confirm", step=step)
    act(r, "start")
    with pytest.raises(Conflict):
        act(r, "backend", backend="igh")
    act(r, "stop")
    saved = r.root / r.run_id / "result.json"
    act(r, "backend", backend="igh")
    assert not r.setup_complete and not r.acks and not r.history
    assert saved.is_file()
    with patch("motorlab.workbench.probe_igh", return_value=dict(ok=True)):
        act(r, "discover")
    with patch("motorlab.workbench.probe_igh", return_value=dict(ok=False)):
        act(r, "setup_confirm")
    assert not r.setup_complete
    with patch("motorlab.workbench.probe_igh", return_value=dict(ok=True)):
        assert act(r, "setup_confirm")["state"] == "HARDWARE_PENDING"
    with pytest.raises(Conflict):
        act(r, "start")
    assert not r.samples


@pytest.mark.parametrize("raw,code,expected", [
    (RAW, 0, True), ("", 0, False), (RAW+RAW.replace("Slave 0", "Slave 1"), 0, False),
    (RAW.replace("0x00003000", "0x00000009"), 0, False),
    (RAW.replace("Flag: +", "Flag: E"), 0, False),
    (RAW.replace("State: PREOP", "State: INIT"), 0, False), (RAW, 1, False),
])
def test_probe_identity_and_errors(tmp_path, monkeypatch, raw, code, expected):
    profile = tmp_path / "device.json"
    profile.write_text(json.dumps(dict(model="TLC57E", vendor_id="0xa79", product_code="0x3000", revision="0x1")))
    monkeypatch.setenv("MOTORLAB_DEVICE_PROFILE", str(profile))
    with patch.object(commissioning.platform, "system", return_value="Linux"), \
         patch.object(commissioning.shutil, "which", return_value="/usr/bin/ethercat"), \
         patch.object(commissioning.subprocess, "run", return_value=SimpleNamespace(stdout=raw, stderr="", returncode=code)) as run:
        result = commissioning.probe_igh()
    assert result["ok"] is expected
    assert run.call_args.args[0] == ["/usr/bin/ethercat", "slaves", "--master", "0", "--verbose"]
    assert not run.call_args.kwargs.get("shell", False)
    assert run.call_args.kwargs["timeout"] == 5


def test_probe_unsupported_missing_cli_timeout(monkeypatch):
    with patch.object(commissioning.platform, "system", return_value="Windows"):
        assert not commissioning.probe_igh()["ok"]
    with patch.object(commissioning.platform, "system", return_value="Linux"), \
         patch.object(commissioning.shutil, "which", return_value=None):
        assert not commissioning.probe_igh()["ok"]
    with patch.object(commissioning.platform, "system", return_value="Linux"), \
         patch.object(commissioning.shutil, "which", return_value="/usr/bin/ethercat"), \
         patch.object(commissioning.subprocess, "run", side_effect=subprocess.TimeoutExpired("ethercat", 5)):
        assert not commissioning.probe_igh()["ok"]


@patch("motorlab.workbench.igh_availability", return_value=dict(available=True, reason="test"))
def test_api_cannot_bypass_gate(availability, tmp_path, monkeypatch):
    monkeypatch.setattr(server, "runner", WorkbenchRunner(tmp_path))
    with TestClient(server.app) as c:
        headers = {"X-MotorLab-Client": "operator-001"}
        for page in ("/setup", "/tests/T001", "/tests/T025", "/summary"):
            assert c.get(page).status_code == 200
        assert c.get("/tests/unknown").status_code == 404
        state = c.get("/api/state", headers=headers).json()
        assert state["state"] == "COMMISSIONING"
        assert c.post("/api/actions/start", headers=headers, json={"revision":state["revision"]}).status_code == 409
        response = c.post("/api/actions/backend", headers=headers, json={"revision":state["revision"], "backend":"igh"})
        assert response.status_code == 200 and response.json()["backend"] == "igh"


@pytest.mark.parametrize("system,executable,available", [
    ("Windows", "/bin/ethercat", False), ("Darwin", None, False),
    ("Linux", None, False), ("Linux", "/bin/ethercat", True),
])
def test_environment_selection(tmp_path, system, executable, available):
    with patch.object(commissioning.platform, "system", return_value=system), \
         patch.object(commissioning.shutil, "which", return_value=executable):
        r = WorkbenchRunner(tmp_path)
        assert r.snapshot("operator-001")["igh"]["available"] is available
        if available:
            act(r, "backend", backend="igh")
            assert not r.setup_complete
        else:
            with pytest.raises(Conflict):
                act(r, "backend", backend="igh")
            assert r.backend == "demo"
            act(r, "setup_confirm")
            assert r.setup_complete


@pytest.mark.parametrize("out,err,code", [
    (RAW,"","OK"),("","","NO_SLAVE"),("","Permission denied","PERMISSION"),
    (RAW.replace("0x00003000","0x00003001"),"","IDENTITY"),
    (RAW.replace("PREOP","INIT"),"","AL_STATE"),("invalid","","FORMAT"),
])
def test_setup_diagnostics_without_profile(monkeypatch,out,err,code):
    monkeypatch.delenv("MOTORLAB_DEVICE_PROFILE",raising=False)
    monkeypatch.setattr(commissioning.platform,"system",lambda:"Linux")
    monkeypatch.setattr(commissioning.shutil,"which",lambda name:"/usr/bin/ethercat")
    monkeypatch.setattr(commissioning.subprocess,"run",lambda *a,**kw:
                        SimpleNamespace(stdout=out,stderr=err,returncode=int(bool(err))))
    d=commissioning.probe_igh()
    assert d["code"]==code and d["ok"]==(code=="OK") and d["hint"]
    assert commissioning.load_profile()["allow_enable"] is False
    monkeypatch.setenv("MOTORLAB_DEVICE_PROFILE","missing-profile.json")
    if out==RAW:
        assert commissioning.probe_igh()["code"]=="PROFILE"
