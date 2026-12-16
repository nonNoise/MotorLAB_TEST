import json
from unittest.mock import patch
import pytest
from fastapi.testclient import TestClient
from motorlab import hardware, server
from motorlab.runner import Conflict
from motorlab.workbench import WorkbenchRunner

PROFILE = dict(model="TLC57E", vendor_id="0xa79", product_code="0x3000", revision=1,
               allow_enable=True, pulses_per_rev=10000, max_travel_pulses=60,
               max_velocity_pps=100, max_following_pulses=20, move_pulses=10)


@pytest.mark.parametrize("change", [dict(allow_enable=False),dict(move_pulses=0),
                                    dict(max_following_pulses=None),dict(pulses_per_rev=True)])
def test_motion_rejects_invalid_profile(change):
    with pytest.raises(Conflict):
        hardware.arguments(2,PROFILE|change)


@pytest.mark.parametrize("change", [dict(move_pulses=60),dict(move_pulses=1000000),dict(max_velocity_pps=19)])
def test_motion_limits_removed(change):
    # Limiter removed: move size is not bounded by travel or velocity.
    assert hardware.arguments(2,PROFILE|change)[1]==(PROFILE|change)["move_pulses"]


class FakeEngine:
    def __init__(self,session,run,args,hold_profile=None):
        self.hold_profile=hold_profile
        self.kind=args[0]
        self.total=args[5] if self.kind==1 else 4000
        self.stopping=self.invalid=False
        self.code=0

    def read(self,rows):
        rows.extend((i,i*1000000,7,7,0,64 if self.kind==0 else 39,8,0,3,5)
                    for i in range(self.total))

    def stop(self):
        self.stopping=True

    def poll(self):
        return self.code


@pytest.fixture
def bench(tmp_path,monkeypatch):
    # Protocol tests inject synthetic settings without enabling disk profiles.
    monkeypatch.setattr(hardware,"load_profile",lambda:PROFILE.copy())
    r=WorkbenchRunner(tmp_path)
    def act(name,**kw):
        return r.action("operator-001",name,dict(revision=r.revision,**kw))
    check=dict(ok=True,devices=[dict(position=0)])
    with patch("motorlab.workbench.igh_availability",return_value={"available":True}), \
         patch("motorlab.workbench.probe_igh",return_value=check), \
         patch("motorlab.hardware.probe_igh",return_value=check), \
         patch("pathlib.Path.is_socket",return_value=True), \
         patch("motorlab.hardware.Engine",FakeEngine):
        act("backend",backend="igh")
        act("discover")
        act("setup_confirm")
        yield r,act


def test_real_protocol_requires_each_stage(bench):
    r,act=bench
    with pytest.raises(Conflict):
        act("hw_select",step=1)
    for kind,count in [(0,4000),(1,500),(1,1000),(1,2000),(1,4000),(2,4000)]:
        if kind==1 and count!=500:
            act("next_hold")
        else:
            act("hw_select",step=kind)
        assert r.hw.target_count==count and not r.acks
        with pytest.raises(Conflict):
            act("next_hold")
        with pytest.raises(Conflict):
            act("hw_start")
        act("hw_confirm")
        act("hw_start")
        r.hw.reader.join()
        r.tick()
        assert r.state=="RESULT" and r.hw.passed==(kind if count==4000 else 0)
        if count<4000:
            with pytest.raises(Conflict):
                act("hw_select",step=2)
        result=json.loads((r.hw.folder/"result.json").read_text(encoding="utf-8"))
        assert not result["simulated"] and result["count"]==result["target_count"]==count
        assert (r.hw.folder/"samples.csv").read_text().count("\n")==count+1


def test_fault_without_603f_before_stop_timeout(bench):
    r,act=bench
    act("start_communication")
    h=r.hw
    h.reader.join()
    h.rows.clear()
    h.process.code=70
    h.process.first_issue=dict(reason=13,statusword=0x0208,error_code=0,samples=0,valid=1)
    r.tick()
    assert h.blocked and r.state=="ABORTED"
    assert all(s in h.message for s in ("reason=13","0x0208","603F=0x0000","exit=70"))
    assert json.loads((h.folder/"result.json").read_text(encoding="utf8"))["first_issue"]["reason"]==13


def test_unknown_stop_blocks_retry(bench):
    r,act=bench
    act("hw_confirm")
    act("hw_start")
    act("stop")
    assert r.hw.process.stopping
    r.hw.process.code=70
    r.hw.reader.join()
    r.tick()
    assert r.state=="ABORTED" and r.hw.blocked
    with pytest.raises(Conflict):
        act("hw_select",step=0)


def test_lan_operator_still_needs_confirmation(bench,monkeypatch):
    r,_=bench
    monkeypatch.setattr(server,"runner",r)
    with TestClient(server.app,client=("192.168.1.2",1234)) as c:
        headers={"X-MotorLab-Client":"operator-001"}

        def post(action):
            return c.post("/api/actions/"+action,headers=headers,json={"revision":r.revision})

        assert post("hw_start").status_code==409
        assert post("hw_confirm").status_code==200
        assert post("hw_start").status_code==200
        r.hw.reader.join()
        r.tick()
        assert r.state=="RESULT"


def test_missing_start_response_blocks_retry(bench):
    r,act=bench
    act("hw_confirm")
    with patch("motorlab.hardware.Engine",side_effect=Conflict("timeout")):
        with pytest.raises(Conflict,match="timeout"):
            act("hw_start")
    assert r.hw.blocked and r.hw.process is None
    assert json.loads((r.hw.folder/"result.json").read_text(encoding="utf-8"))["status"]=="ABORTED"
    with pytest.raises(Conflict):
        act("hw_start")


@pytest.mark.parametrize("code,reason", [(69,"RT優先度"), (72,"SCHED_FIFO"), (73,"mlockall")])
def test_rt_failure_visible_and_blocked(bench, code, reason):
    r,act=bench
    act("hw_confirm")
    act("hw_start")
    r.hw.reader.join()
    r.hw.process.code=code
    r.tick()
    info=r.hw.info()
    assert info["blocked"] and f"exit={code}" in info["problem"]
    assert reason in info["problem"] and "保存失敗" not in info["problem"]


def test_save_error_preserves_stop_result(bench):
    r,act=bench
    act("hw_confirm")
    act("hw_start")
    r.hw.reader.join()
    with patch("motorlab.hardware.write_json",side_effect=OSError("disk full")):
        r.tick()
    info=r.hw.info()
    assert info["blocked"] and "保存失敗 disk full" in info["problem"]
    assert "速度ゼロ確認" in info["problem"] and "停止未確認" not in info["problem"]


@pytest.mark.parametrize("status,speed,valid", [
    (0x0231,0,True), (0x0240,0,True), (0x0233,0,False), (0x0237,0,False),
    (0x0239,0,False), (0x0231,-1,False)])
def test_communication_only_statusword(bench,status,speed,valid):
    r,act=bench
    act("hw_confirm")
    act("hw_start")
    r.hw.reader.join()
    r.hw.rows=[(*row[:4],speed,status,*row[6:]) for row in r.hw.rows]
    r.tick()
    assert (r.state=="RESULT")==valid
    assert r.hw.passed==(0 if valid else -1)
    if valid:
        assert "運転許可OFF" in r.hw.stop and "電源遮断は未確認" in r.hw.stop


def test_hold_lists_only_missing_profile_fields():
    with pytest.raises(Conflict) as failure:
        hardware.arguments(1,dict(allow_enable=False,max_velocity_pps=100))
    message = str(failure.value)
    for key in ("allow_enable","pulses_per_rev","max_travel_pulses","max_following_pulses"):
        assert key in message
    assert "max_velocity_pps" not in message and "move_pulses" not in message
    assert hardware.arguments(1,PROFILE | dict(move_pulses=None))[1]==0


def test_hold_application_requires_separate_start(bench):
    r,act=bench
    hold=dict(fixture_checked=True,limits_checked=True,pa002=2,
              pulses_per_rev=10000,max_travel_pulses=60,max_velocity_pps=100,max_following_pulses=20)
    with pytest.raises(Conflict):
        act("apply_hold",hold=hold)
    act("hw_confirm")
    act("hw_start")
    r.hw.reader.join()
    r.tick()
    act("hw_select",step=1)
    original=r.hw.profile.copy()
    for change in (dict(fixture_checked=False),dict(pa002=1),dict(limits_checked=False),
                   dict(max_travel_pulses=0),dict(pulses_per_rev=399)):
        with pytest.raises(Conflict):
            act("apply_hold",hold=hold|change)
    snapshot=act("apply_hold",hold=hold)
    assert snapshot["hardware"]["session_hold"] and not (r.root/"profiles").exists()
    assert hardware.arguments(1,r.hw.profile)==[1,0,60,100,20]
    with pytest.raises(Conflict):
        hardware.arguments(2,r.hw.profile)
    assert hardware.settings()==original and r.hw.profile["move_pulses"] is None
    assert not r.acks and r.state=="SETUP" and r.hw.process is None
    with pytest.raises(Conflict):
        act("hw_start")
    act("hw_confirm")
    act("hw_start")
    assert r.hw.process.hold_profile==r.hw.profile
    r.hw.reader.join()
    r.tick()
    act("next_hold")
    assert r.hw.target_count==1000
    act("apply_hold",hold=hold|dict(max_travel_pulses=30))
    assert r.hw.target_count==500 and r.hw.current_limits()[0]==30
    assert not r.acks and not r.hw.process


@pytest.mark.parametrize("status,target,valid", [(0x0237,7,True),(0x0231,7,False),(0x0237,8,False)])
def test_hold_record_requires_enabled_and_fixed_target(bench,status,target,valid):
    r,act=bench
    r.hw.passed=0
    act("hw_select",step=1)
    act("hw_confirm")
    act("hw_start")
    r.hw.reader.join()
    row=r.hw.rows[200]
    r.hw.rows[200]=(*row[:2],target,*row[3:5],status,*row[6:])
    r.tick()
    assert (r.state=="RESULT")==valid
    assert "運転許可OFF" in r.hw.stop


def test_aborted_hold_never_advances(bench):
    r,act=bench
    r.hw.passed=0
    act("hw_select",step=1)
    act("hw_confirm")
    act("hw_start")
    r.hw.reader.join()
    r.hw.process.code=14
    r.tick()
    with pytest.raises(Conflict):
        act("next_hold")
    act("hw_select",step=1)
    assert r.hw.target_count==500 and not r.acks and r.hw.passed==0


def test_apply_at_discovery_survives_recheck_and_resets(bench):
    r,act=bench
    act("setup_reset")
    values=dict(fixture_checked=True,limits_checked=True,pa002=2,staged_hold_limits=True,
                pulses_per_rev=1000,max_travel_pulses=1000,max_velocity_pps=1000,max_following_pulses=1000)
    with pytest.raises(Conflict):
        act("apply_hold",hold=values)
    assert act("discover")["hold_setup"]["profile"]["pulses_per_rev"]==10000
    saved=act("apply_hold",hold=values)
    assert not saved["setup_complete"] and r.hw is None
    assert saved["hold_setup"]["session_hold"] and saved["hold_setup"]["staged"]
    assert hardware.settings()==PROFILE
    assert act("setup_confirm")["hardware"]["kind"]==0
    assert r.hw.session_hold and r.hw.profile["pulses_per_rev"]==1000
    act("hw_confirm")
    act("hw_start")
    assert r.hw.process.hold_profile is None
    r.hw.reader.join()
    r.tick()
    assert act("hw_select",step=1)["hardware"]["effective_limits"]==[125,125,125]
    act("setup_reset")
    assert not act("discover")["hold_setup"]["session_hold"]
    act("setup_confirm")
    assert r.hw.profile==PROFILE


def test_staged_hold_limits(bench):
    r,_=bench
    h=r.hw
    h.kind=1
    h.profile.update(max_travel_pulses=1000,max_velocity_pps=31,max_following_pulses=1)
    assert h.current_limits()==[1000,31,1]
    h.profile["staged_hold_limits"]=True
    for index,limits in enumerate([[125,3,1],[250,7,1],[500,15,1],[1000,31,1]]):
        h.hold_index=index
        assert h.info()["effective_limits"]==limits
    h.kind=2
    assert h.current_limits()==[1000,31,1]


def test_reference_uses_measured_rest_and_clears_on_failure(bench):
    r,act=bench
    act("hw_confirm")
    act("hw_start")
    r.hw.reader.join()
    for i,position in enumerate((-2,6,10)):
        row=r.hw.rows[i]
        r.hw.rows[i]=(*row[:3],position,*row[4:])
    r.tick()
    info=act("hw_select",step=1)["hardware"]
    assert info["rest_reference"]==dict(start=-2,span=12,travel=12,speed=0)
    assert r.hw.profile==PROFILE
    act("hw_select",step=0)
    act("hw_confirm")
    act("hw_start")
    r.hw.reader.join()
    r.hw.process.code=14
    r.tick()
    assert r.hw.rest_reference is None


def test_saved_hold_requires_fresh_browser_confirmation(bench,tmp_path,monkeypatch):
    r,act=bench
    from motorlab import commissioning
    monkeypatch.setattr(hardware,"load_profile",commissioning.load_profile)
    old=PROFILE|dict(move_pulses=None,staged_hold_limits=True)
    path=tmp_path/"hold.json"
    path.write_text(json.dumps(old))
    monkeypatch.setenv("MOTORLAB_DEVICE_PROFILE",str(path))
    act("setup_reset")
    preview=act("discover")["hold_setup"]
    assert not preview["hold_candidate"] and not preview["enabled"]
    assert not preview["staged"] and all(v is None for v in preview["profile"].values())
    act("setup_confirm")
    act("hw_confirm")
    act("hw_start")
    r.hw.reader.join()
    r.tick()
    act("hw_select",step=1)
    with pytest.raises(Conflict):
        act("hw_confirm")
    act("apply_hold",hold=old|dict(fixture_checked=True,limits_checked=True,pa002=2))
    act("hw_confirm")
    act("hw_start")
    assert r.hw.process.hold_profile==r.hw.profile
    assert not r.hw.hold_candidate and r.hw.session_hold
    assert json.loads(path.read_text())==old
    r.hw.reader.join()
    r.tick()
    assert r.state=="RESULT"


def test_config_rejected_before_worker_requires_new_ok(bench):
    r,act=bench
    act("hw_confirm")
    with patch("motorlab.hardware.Engine",side_effect=hardware.StartRejected("CONFIG_WAVE","START_RUN",0)):
        with pytest.raises(Conflict,match="試験未開始"):
            act("hw_start")
    assert not r.hw.blocked and not r.acks and r.state=="SETUP"
    assert "CONFIG_WAVE" in r.hw.info()["rejection"]
    assert r.hw.stop=="試験未開始"
    assert json.loads((r.hw.folder/"result.json").read_text(encoding="utf8"))["status"]=="REJECTED"
    with pytest.raises(Conflict):
        act("hw_start")


def test_one_hold_then_prepare_move(bench):
    r,act=bench
    with pytest.raises(Conflict):
        act("finish_hold")
    for kind in (0,1):
        act("hw_select",step=kind)
        act("hw_confirm")
        act("hw_start")
        r.hw.reader.join()
        r.tick()
    assert r.hw.target_count==500
    status=act("finish_hold")
    assert status["hardware"]["kind"]==2 and not r.acks and r.hw.process is None
    with pytest.raises(Conflict):
        act("hw_start")


def test_combined_button_only_for_communication(bench):
    r,act=bench
    act("start_communication")
    assert r.state=="RUNNING" and r.acks and r.hw.kind==0
    r.hw.reader.join()
    r.tick()
    act("hw_select",step=1)
    with pytest.raises(Conflict):
        act("start_communication")
    assert r.state=="SETUP" and not r.acks and not r.hw.process
