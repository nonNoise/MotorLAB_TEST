import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from motorlab import handturn
from motorlab.models import asset_folder, field
from motorlab.runner import Conflict
from motorlab.workbench import WorkbenchRunner

DEV=dict(master=0,position=0,vendor_id="0xa79",product_code="0x3000",
         revision="1",serial="0",state="PREOP",flag="+",name="TLC57-E")


def test_read_only(monkeypatch):
    addresses=[]
    def run(cmd,**kwargs):
        assert cmd[1]=="upload"
        addresses.append(cmd[-2])
        raw={"0x6041":b"0x0231 561","0x606C":b"0","0x6064":b"0xfffff445 -3003"}
        return SimpleNamespace(returncode=0,stdout=raw[cmd[-2]])
    monkeypatch.setattr("motorlab.handturn.subprocess.run",run)
    p=handturn.read_point(dict(devices=[DEV],executable="mock"))
    assert p["position"]["value"]==-3003
    assert addresses==["0x6041","0x606C","0x6064","0x6064","0x6041","0x606C"]


@pytest.mark.parametrize("values",[[39],[33,5],[33,0,12,13],[33,0,10,10,39],[33,0,10,10,33,4]])
def test_not_at_rest(values,monkeypatch):
    def run(cmd,**kwargs):
        return SimpleNamespace(returncode=0,stdout=str(values.pop(0)).encode())
    monkeypatch.setattr("motorlab.handturn.subprocess.run",run)
    with pytest.raises(Conflict):
        handturn.read_point(dict(devices=[DEV],executable="mock"))


def point(n):
    return dict(position=field(n,"pulse","scanned"))


def test_signed_measurement_does_not_change_command_resolution(tmp_path):
    ref=dict(key="test",asset="unit-A",scan="s",settings=dict(
        resolution=dict(command_per_rev=field(10000,"pulse/rev","scanned"))))
    r=handturn.finish(tmp_path,ref,point(5000),point(-4999))
    assert r["feedback_per_turn"]==field(9999,"pulse/rev","measured")
    assert r["difference"]["value"]==-1 and r["signed_delta"]["value"]==-9999
    assert ref["settings"]["resolution"]["command_per_rev"]["value"]==10000
    ref["settings"]={}
    r=handturn.finish(tmp_path,ref,point(0),point(4000))
    assert r["difference"]["value"] is None and r["command_per_rev"]["value"] is None
    assert len(list((asset_folder(tmp_path,ref)/"turns").glob("*.json")))==2
    for stop in [0,-2147483648]:
        with pytest.raises(Conflict):
            handturn.finish(tmp_path,ref,point(0),point(stop))


def test_turn_lock_and_reset(tmp_path,monkeypatch):
    monkeypatch.delenv("MOTORLAB_DEVICE_PROFILE",raising=False)
    runner=WorkbenchRunner(tmp_path)
    def act(name,**kwargs):
        return runner.action("operator-001",name,dict(revision=runner.revision,**kwargs))
    report=dict(devices=[DEV],ok=True)
    with patch("motorlab.workbench.igh_availability",return_value={"available":True}), \
            patch("motorlab.workbench.probe_igh",return_value=report), \
            patch("motorlab.handturn.read_point",side_effect=[point(0),point(0),point(1),point(10001)]), \
            patch("motorlab.hardware.Engine") as engine:
        act("backend",backend="igh")
        act("discover")
        with pytest.raises(Conflict):
            act("turn_start")
        act("turn_start",manual_confirmed=True)
        for name in ("setup_confirm","backend","setup_reset","discover","apply_hold","start_communication"):
            with pytest.raises(Conflict):
                act(name)
        act("turn_cancel",manual_confirmed=True)
        assert runner.discovery is None
        act("discover")
        act("turn_start",manual_confirmed=True)
        report["devices"]=[DEV|dict(serial="44")]
        with pytest.raises(Conflict):
            act("turn_end",manual_confirmed=True)
        assert runner.turn_start
        report["devices"]=[DEV]
        with pytest.raises(Conflict):
            act("turn_end",manual_confirmed=True)
        act("turn_cancel",manual_confirmed=True)
        act("discover")
        act("turn_start",manual_confirmed=True)
        state=act("turn_end",manual_confirmed=True)
        assert state["turn_result"]["feedback_per_turn"]["value"]==10000
        assert not runner.preview.profile["allow_enable"]
        assert json.loads(next(tmp_path.rglob("turns/*.json")).read_text())["id"]==state["turn_result"]["id"]
        act("setup_confirm")
        assert runner.hw.turn_result==state["turn_result"]
        act("setup_reset")
        assert not runner.turn_result
        engine.assert_not_called()
