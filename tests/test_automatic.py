"""No hardware access. Simulate a quantized axis, including stop and bad frames."""
import json
import time
from types import SimpleNamespace
import pytest
from motorlab import hardware,workbench,inventory
from motorlab.runner import Conflict
from motorlab.fixtures import registry, check_limits


@pytest.fixture
def rig(monkeypatch,tmp_path):
    monkeypatch.delenv("MOTORLAB_DEVICE_PROFILE",raising=False)
    sdo={"0x6064":0,"0x6502":165,"0x230C":4000,"0x2301":2,"0x2302":10000}
    device=dict(master=0,position=0,name="TLC57-E",vendor_id="0xa79",product_code="0x3000",
                revision="1",serial="1",flag="+",state="PREOP",dc=True)
    def read(args,**kw):
        assert args[1] in ("pdos","upload")
        if args[-2] not in sdo:
            return SimpleNamespace(returncode=1,stderr=b"missing")
        return SimpleNamespace(returncode=0,stdout=str(sdo[args[-2]]).encode())
    def probe():
        return dict(ok=True,executable="fake",exit_code=0,devices=[device.copy()])
    calls=[]
    class Engine:
        def __init__(self,session,run,args,automatic=False,signal_plan=None,**kw):
            assert automatic
            calls.append(args[0])
            self.kind=args[0]
            self.signal=signal_plan
            self.code=0
            self.invalid=False
            self.total=sum(self.signal[k] for k in ("pre","duration","post")) if self.signal else (
                args[5] if self.kind else 4000)

        def read(self,rows):
            s=self.signal
            for i in range(self.total):
                x=0
                if s:
                    t=max(0,min(i-s["pre"],s["duration"]))
                    if s["shape"]==2:
                        x=round(s["rate"]*max(t-s["rise"]/2,0)/1000)
                    elif t:
                        x=s["amplitude"]
                v=s["amplitude"] if s and s["shape"]==1 and 0<t<=1000 else 0
                rows.append((i,i*1000000,x,x,v,39 if self.kind else 0x231,8,0,3,5))

        def poll(self):
            return self.code

        def stop(self):
            self.code=10

    monkeypatch.setattr(hardware,"Engine",Engine)
    monkeypatch.setattr(hardware,"probe_igh",probe)
    monkeypatch.setattr(workbench,"probe_igh",probe)
    monkeypatch.setattr(workbench,"igh_availability",lambda:dict(available=True))
    monkeypatch.setattr(inventory,"subprocess",SimpleNamespace(run=read,TimeoutExpired=TimeoutError))
    monkeypatch.setattr("pathlib.Path.is_socket",lambda self:True)
    r=workbench.WorkbenchRunner(tmp_path)
    def act(name,**kw):
        return r.action("operator-001",name,dict(revision=r.revision,**kw))
    act("backend",backend="igh")
    act("discover")
    def start():
        return act("auto_start",auto_token=r.auto_offer["token"],fixture_confirmed=True,limits_confirmed=True)
    def tick():
        if r.hw.process:
            r.hw.reader.join()
        r.last_seen=time.monotonic()
        r.automatic.due=0
        r.tick()
    return SimpleNamespace(r=r,act=act,start=start,tick=tick,calls=calls,sdo=sdo,device=device)


def test_auto_all_and_fresh_batch(rig,monkeypatch):
    b=rig
    r=b.r
    with pytest.raises(Conflict):
        b.act("auto_start",auto_token=r.auto_offer["token"])
    with pytest.raises(Conflict):
        b.act("auto_start",auto_token="old",fixture_confirmed=True,limits_confirmed=True)
    assert not b.calls
    b.start()
    with pytest.raises(Conflict):
        b.act("setup_reset")
    for _ in range(80):
        if not r.automatic.active:
            break
        b.tick()
    result=json.loads((r.root/r.automatic.id/"summary.json").read_text(encoding="utf8"))
    assert result["completed"],result["message"]
    folder=r.root/r.automatic.id
    for filename in ("TLC57-E_Model","Preliminary_Model","Fixture_Model","operating_envelope",
                     "result","identified_model","validation"):
        assert json.loads((folder/(filename+".json")).read_text(encoding="utf8"))
    assert result["history"][0]["run"] in (folder/"report.html").read_text(encoding="utf8")
    assert b.calls[:4]==[0,1,2,2]
    assert result["coarse"]["passed"]
    assert result["coarse"]["integral_pulse"]==3
    assert [row["conditions"]["amplitude"] for row in result["history"][2:4]]==[3,6]
    assert result["minimum"]["step"]==3
    assert result["minimum"]["start"]==3
    assert result["minimum"]["stable"]==3
    speeds=[x for x in result["history"] if x["label"].startswith("10 ")]
    assert [x["conditions"]["rate"] for x in speeds]==[3,3,4,4,6,6,9,9,10,10]
    assert result["motor_max_rpm"] is None
    assert result["stable_increment"]==1
    assert len(result["speed_trials"])==10
    assert all(t["confirmed"] and t["observation_s"]>=t["required_s"] for t in result["speed_trials"])
    assert result["speed_ceiling_rpm"]==pytest.approx(.06)
    assert result["best_speed"]["runs"]==[x["run"] for x in speeds[-2:]]
    assert result["best_speed"]["target_rpm"]==pytest.approx(.06)
    assert result["best_speed"]["measured_rpm"]==pytest.approx(.06,rel=.1)
    assert result["speed_end"]=="試験範囲の上端まで追従。追従限界は未検出"
    assert 0<result["extra"]<=5
    assert result["required"]["discrete_model"] is None
    assert len({x["label"] for x in result["history"]})==19
    for item in result["history"]:
        assert (r.root/item["run"]/"samples.csv").is_file()
    assert "prior" not in result and result["measurement_scope"]=="current_batch"
    b.act("setup_reset")
    b.act("discover")
    from pathlib import Path
    original=Path.read_text
    def reject_history(path,*args,**kw):
        assert path.parent.name!="automatic", "past result read by new batch"
        return original(path,*args,**kw)
    monkeypatch.setattr(Path,"read_text",reject_history)
    b.start()
    assert r.hw.ref["scan"]!=result["model_ref"]["scan"]
    assert r.automatic.view()["minimum"]=={}
    assert r.automatic.view()["measured_peaks"]=={}
    assert r.automatic.view()["best_speed"] is None
    b.act("auto_stop")
    b.tick()
    assert r.state=="ABORTED"


@pytest.mark.parametrize("fault",["stop","disconnect","missing","exit","device","sdo","gap","expired","limit"])
def test_no_restart(rig,fault):
    b=rig
    b.start()
    r=b.r
    r.hw.reader.join()
    if fault=="missing":
        r.hw.rows.pop()
    if fault=="exit":
        r.hw.process.code=70
    if fault=="stop":
        r.action("operator-001","auto_stop",dict(revision="stale"))
    if fault=="disconnect":
        r.last_seen-=2
    r.tick()
    if fault=="device":
        b.device["serial"]="2"
    if fault=="sdo":
        b.sdo["0x2302"]=9999
    if fault=="gap":
        r.last_seen-=2
    if fault=="expired":
        r.automatic.adaptive.deadline=0
    r.automatic.due=0
    r.tick()
    if fault=="limit":
        r.hw.reader.join()
        row=list(r.hw.rows[-1])
        row[3]=r.automatic.plan["motion"]["max_following_pulses"]
        r.hw.rows[-1]=row
        b.tick()
    for _ in range(4):
        r.tick()
    assert not r.automatic.active and r.state=="ABORTED"
    assert b.calls==([0,1] if fault=="limit" else [0])
    with pytest.raises(Conflict):
        b.act("hw_start")


def test_no_resolution(rig):
    del rig.sdo["0x230C"]
    rig.act("discover")
    assert not rig.r.auto_offer["motion"]
    rig.start()
    rig.tick()
    rig.tick()
    assert rig.calls==[0] and rig.r.automatic.skipped
    view=rig.r.automatic.view()
    assert "エンコーダ分解能" in view["motion_block_reason"]
    assert "encoder_per_rev=null" in view["guidance"]


def test_blank_speed_uses_normal_plan_and_requires_approval(rig):
    baseline=rig.r.auto_offer
    rig.act("discover",explore=True)
    plan=rig.r.auto_offer
    assert plan["motion"]==baseline["motion"]
    assert "feedback_peak_pps" not in plan and "sweep" not in plan
    with pytest.raises(Conflict):
        rig.act("auto_start",auto_token=plan["token"],fixture_confirmed=True)
    assert not rig.calls
    rig.start()
    rig.tick()
    rig.tick()
    assert rig.calls==[0,1]


def test_fixture_limits(rig):
    r=rig.r
    p=r.auto_offer["motion"]
    f=dict(id="arm",arm="a",hub="b",name="test",model_key=r.preview.model["key"],
           mass_g=1,radius_mm=1,max_load_g=2,mounting="mock",min_position_pulses=-p["budget"],
           max_position_pulses=p["budget"],**p)
    (r.root/"fixtures.json").write_text(json.dumps([f]))
    check_limits(registry(r.root)["arm"],p,f["model_key"])
    rig.act("discover",fixture_id="arm")
    with pytest.raises(Conflict):
        rig.start()
    rig.act("discover",fixture_id="arm",feedback_rpm="1")
    assert not r.auto_offer["motion"]
    f["max_velocity_pps"]-=1
    (r.root/"fixtures.json").write_text(json.dumps([f]))
    rig.act("discover",fixture_id="arm")
    assert not r.auto_offer["motion"]

def test_response_loss_and_budget():
    from motorlab.adaptive import Adaptive, MAX_EXTRA
    a=Adaptive()
    hit=dict(point=2,rotation_detected=True,timing_valid=True,peak_error_pulse=0,threshold_pulse=2)
    s=dict(recipe="step",index=0,results=[hit],plans=[dict(signal={})])
    h=SimpleNamespace(series=s,profile=dict(max_following_pulses=2))
    a.extra=MAX_EXTRA
    a.observe(h)
    assert len(s["plans"])==1
    s["results"].append(dict(hit,rotation_detected=False))
    with pytest.raises(Conflict,match="応答低下"):
        a.observe(h)


def test_reject_changed_profile_and_stale_confirmations(rig):
    b=rig
    old=b.r.auto_offer
    b.act("discover")
    with pytest.raises(Conflict):
        b.act("auto_start",auto_token=old["token"],fixture_confirmed=True,limits_confirmed=True)
    b.start()
    b.tick()
    b.r.hw.base_profile["allow_enable"]=True
    b.tick()
    assert b.calls==[0] and b.r.state=="ABORTED"


@pytest.mark.parametrize("address,value",[("0x2302",20000),("0x230C",None),("0x6064",-1)])
def test_confirm_refreshes_and_invalidates_changed_settings(rig,address,value):
    old=rig.r.auto_offer["scan"]
    if value is None:
        del rig.sdo[address]
    else:
        rig.sdo[address]=value
    with pytest.raises(Conflict,match="変化"):
        rig.start()
    assert not rig.calls and not rig.r.setup_complete
    assert rig.r.discovery["inventory"][0]["scan"]!=old
    assert not rig.r.auto_offer
    rig.act("discover")
    if value is None:
        assert not rig.r.auto_offer["motion"]
    elif address=="0x2302":
        assert rig.r.auto_offer["motion"]["pulses_per_rev"]==value
    else:
        assert rig.r.auto_offer["motion"]["center"]==value


def test_insufficient_plateau_stops_before_second_run(rig):
    rig.start()
    r=rig.r
    for _ in range(75):
        if r.hw.process and r.automatic.step==10:
            break
        rig.tick()
    assert r.automatic.step==10
    r.automatic.adaptive.stable_increment=10
    count=len(rig.calls)
    rig.tick()
    assert r.state=="ABORTED" and len(rig.calls)==count
    trial,=r.automatic.view()["speed_trials"]
    assert trial["observation_s"]<trial["required_s"] and not trial["confirmed"]
    assert not r.automatic.view()["best_speed"]


def test_failed_second_run_keeps_previous_speed(rig):
    rig.start()
    r=rig.r
    for _ in range(75):
        if r.hw.process and r.automatic.step==10 and r.hw.series["index"]==3:
            break
        rig.tick()
    assert r.automatic.adaptive.best_speed["target_pps"]==3
    r.hw.reader.join()
    r.hw.rows[:]=[row[:3]+(0,)+row[4:] for row in r.hw.rows]
    rig.tick()
    assert r.state=="ABORTED" and not r.automatic.active
    assert r.automatic.view()["best_speed"]["target_pps"]==3
    assert r.automatic.view()["speed_end"]


def test_separate_feedback_approval(rig):
    b=rig
    plan=b.r.auto_offer
    b.act("discover",feedback_rpm="0.5")
    offered=b.r.auto_offer
    assert offered["feedback_peak_pps"]==83
    assert offered["motion"]==plan["motion"]
    assert offered["speed_ceiling_rpm"]==plan["speed_ceiling_rpm"]
    with pytest.raises(Conflict,match="実測速度"):
        b.start()
    assert not b.calls
    b.act("auto_start",auto_token=offered["token"],fixture_confirmed=True,
          limits_confirmed=True,feedback_confirmed=True)
    b.tick()
    b.tick()
    assert b.r.hw.meta["effective_limits"]["max_velocity_pps"]==12
    b.tick()
    b.tick()
    h=b.r.hw
    assert h.kind==2 and h.meta["effective_limits"]["max_velocity_pps"]==83
    assert h.meta["effective_limits"]["command_velocity_pps"]==12
    h.reader.join()
    h.process.code=14
    h.process.first_issue=dict(reason=14,statusword=0x1237,error_code=0,
        samples=1461,valid=1,speed=625,position=2,base=0,command=3,
        velocity_limit=83,output_check=False,
        stop_trace=[[0,1,2,625,0x1237,15],[1000000,1,2,0,0x1237,2]])
    b.tick()
    assert "連続超過 1 周期" in h.message
    assert h.info()["stop_trace"] and (h.folder/"stop_trace.csv").is_file()
    batch=b.r.automatic
    assert batch.partial_report and not batch.active and not batch.completed
    assert batch.view()["next"] is None and len(batch.coverage)==19
    assert batch.coverage["03 微小移動"]=="restricted"
    assert b.calls==[0,1,2]
    folder=b.r.root/batch.id
    partial=json.loads((folder/"Preliminary_Model.json").read_text(encoding="utf8"))["coarse"]["partial"]
    assert partial["error_pulse"]==1 and not partial["opposite_sign"]
    assert partial["summary"] in (folder/"report.html").read_text(encoding="utf8")
    assert b.r.automatic.coarse["peak_pps"]==625
    assert b.r.automatic.coarse["speed_trip"]==dict(raw_pps=625,limit_pps=83,raw_rpm=3.75,limit_rpm=.498)
    assert not b.r.automatic.view()["speed_trials"]
    assert not b.r.automatic.coarse["passed"]
    assert "3.75 rpm" in h.message and "625 > 83" in h.message
    assert b.r.state=="ABORTED"
    b.act("setup_reset")
    b.act("discover")
    assert "feedback_peak_pps" not in b.r.auto_offer


@pytest.mark.parametrize("bad",["motion","speed","direction","rest","timing"])
def test_coarse_failure_blocks_full_move(rig,bad):
    rig.start()
    for _ in range(4):
        rig.tick()
    h=rig.r.hw
    assert rig.r.automatic.probing and h.profile["move_pulses"]==3
    h.reader.join()
    for i,row in enumerate(h.rows):
        row=list(row)
        if bad=="motion":
            row[3]=0
        if bad=="speed":
            row[4]=0
        if bad=="direction":
            row[3]=-row[3]
        if bad=="rest" and i==3995:
            row[4]=1
        if bad=="timing" and i==1234:
            row[1]+=300000
        h.rows[i]=tuple(row)
    rig.tick()
    rig.tick()
    assert rig.r.state=="ABORTED" and not rig.r.automatic.active
    assert not rig.r.automatic.coarse["passed"] and rig.calls==[0,1,2]
    result=json.loads((h.folder/"result.json").read_text(encoding="utf8"))
    assert result["coarse"]==rig.r.automatic.coarse


def test_explore_requires_machine_limit_and_separate_approval(rig):
    b=rig
    b.act("discover",explore=True)
    assert b.r.auto_offer["motion"]["max_velocity_pps"]==12
    b.act("discover",explore=True,feedback_rpm="0.5")
    plan=b.r.auto_offer
    assert plan["sweep"]["top"]==29
    assert plan["feedback_peak_pps"]==83
    assert plan["motion"]["max_velocity_pps"]==12
    args=dict(auto_token=plan["token"],fixture_confirmed=True,limits_confirmed=True,feedback_confirmed=True)
    with pytest.raises(Conflict,match="工程10"):
        b.act("auto_start",**args)
    assert not b.calls
    b.act("auto_start",sweep_confirmed=True,**args)
    for _ in range(110):
        if not b.r.automatic.active:
            break
        b.tick()
        if b.r.hw.process and b.r.hw.kind:
            p=b.r.hw.profile
            assert p["max_velocity_pps"]==(max(12,b.r.hw.signal["rate"]) if b.r.automatic.step==10 else 12)
            assert p["max_travel_pulses"]==109
    result=b.r.automatic.view()
    assert result["completed"],result["message"]
    assert result["best_speed"]["target_pps"]==29
    assert result["speed_ceiling_rpm"]==pytest.approx(.174)
    assert [x["target_pps"] for x in result["speed_trials"]]==[n for n in (3,4,6,9,13,19,28,29) for _ in range(2)]
    assert b.r.hw.profile["max_velocity_pps"]==12


def test_explore_fixture_caps_and_abort(rig):
    b=rig
    r=b.r
    f=dict(r.auto_offer["motion"],id="test",arm="a",hub="b",name="sim",model_key=r.preview.model["key"],
           mass_g=1,radius_mm=1,max_load_g=2,mounting="mock",min_position_pulses=-3000,
           max_position_pulses=3000,max_velocity_pps=22)
    path=r.root/"fixtures.json"
    path.write_text(json.dumps([f]))
    b.act("discover",fixture_id="test",explore=True,feedback_rpm="1")
    assert not r.auto_offer["motion"]
    b.act("discover",fixture_id="test",explore=True)
    plan=r.auto_offer
    assert plan["sweep"]["top"]==19 and plan["feedback_peak_pps"]==22
    b.act("auto_start",auto_token=plan["token"],fixture_confirmed=True,limits_confirmed=True,
          feedback_confirmed=True,sweep_confirmed=True,isolation_confirmed=True)
    for _ in range(75):
        if r.hw.process and r.automatic.step==10:
            break
        b.tick()
    assert r.hw.profile["max_velocity_pps"]==12
    count=len(b.calls)
    r.hw.process.code=14
    r.hw.process.first_issue=dict(reason=14,statusword=0x1237,error_code=0,
        samples=1600,valid=1,speed=0,position=0,base=0,command=4,
        velocity_limit=22,output_check=False)
    b.tick()
    assert r.automatic.view()["speed_guard"]["tracking_error_pulse"]==4
    assert r.automatic.view()["tracking_loss"] is None
    assert not r.automatic.active and len(b.calls)==count
    assert r.hw.profile["max_velocity_pps"]==12
    assert not r.automatic.view()["best_speed"]


def test_registered_sweep_requires_position_budget_and_unchanged_fixture(rig):
    r=rig.r
    f=dict(r.auto_offer["motion"],id="axis",arm="a",hub="b",name="sim",model_key=r.preview.model["key"],
           mass_g=1,radius_mm=1,max_load_g=2,mounting="mock",min_position_pulses=-3000,
           max_position_pulses=3000,max_velocity_pps=110,max_travel_pulses=500,max_acceleration_pps2=110)
    f["speed_sweep"]=dict(max_velocity_pps=111,max_travel_pulses=500,max_acceleration_pps2=110)
    path=r.root/"fixtures.json"
    path.write_text(json.dumps([f]))
    with pytest.raises(Conflict):
        registry(r.root)
    f["speed_sweep"]["max_velocity_pps"]=110
    path.write_text(json.dumps([f]))
    rig.act("discover",fixture_id="axis",explore=True)
    assert not r.auto_offer["motion"]
    f.update(min_position_pulses=-20000,max_position_pulses=20000)
    path.write_text(json.dumps([f]))
    rig.act("discover",fixture_id="axis",explore=True)
    plan=r.auto_offer
    assert plan["sweep"]["top"]==99 and plan["motion"]["budget"]>10000
    rig.act("auto_start",auto_token=plan["token"],fixture_confirmed=True,limits_confirmed=True,
            feedback_confirmed=True,sweep_confirmed=True,isolation_confirmed=True)
    for _ in range(100):
        if r.hw.process and r.automatic.step==10 and r.hw.signal["rate"]>29:
            break
        rig.tick()
    assert r.hw.profile["max_travel_pulses"]==500 and r.hw.signal["accel"]==110
    assert r.hw.profile["max_velocity_pps"]==r.hw.signal["rate"]
    count=len(rig.calls)
    f["speed_sweep"]["max_velocity_pps"]=109
    path.write_text(json.dumps([f]))
    rig.tick()
    rig.tick()
    assert len(rig.calls)==count and r.state=="ABORTED"
    assert r.hw.profile["max_travel_pulses"]==109


def test_explore_checks_raw_speed_setting_without_converting(rig):
    rig.sdo["0x6080"]=123
    rig.act("discover",explore=True,feedback_rpm="0.5")
    plan=rig.r.auto_offer
    assert plan["feedback_peak_pps"]==83
    rig.act("auto_start",auto_token=plan["token"],fixture_confirmed=True,limits_confirmed=True,
            feedback_confirmed=True,sweep_confirmed=True)
    rig.tick()
    rig.sdo["0x6080"]=124
    rig.tick()
    assert rig.calls==[0] and rig.r.state=="ABORTED"
    assert "再読取" in rig.r.automatic.message


@pytest.mark.parametrize("windows,detected", [([6,6,6],True),([6,10,6],False),([14,14,14],False)])
def test_tracking_loss_requires_persistent_shortfall(windows,detected):
    from motorlab.adaptive import Adaptive
    a=Adaptive()
    a.stable_increment=1
    a.best_speed=dict(target_rpm=.03)
    m=dict(point=10,plateau_s=3,plateau_delta_pulse=sum(windows),window_pps=windows,
           timing_valid=True,stable=False,rotation_detected=True,max_position_change_pulse=1,
           run_id="run",peak_error_pulse=1)
    h=SimpleNamespace(profile=dict(pulses_per_rev=10000,max_following_pulses=3),
                      series=dict(recipe="speed",results=[m],config=dict(tolerance=10)),
                      summary=dict(speed=14))
    with pytest.raises(Conflict):
        a.observe(h)
    assert bool(a.tracking_loss)==detected
    assert not a.speed_trials[0]["confirmed"]
    if detected:
        assert a.tracking_loss["last_stable_target_rpm"]==.03
        assert a.tracking_loss["deviation_pct"]==-40


def test_velocity_raw_only_is_not_a_guard(rig):
    rig.sdo.update({"0x6080":625,"0x607F":999,"0x6081":2222})
    rig.act("discover")
    plan=rig.r.auto_offer
    assert plan["motor_velocity"]==dict(pps=None,sdo=None,raw_6080=625,raw_607f=999)
    assert "feedback_peak_pps" not in plan
    rig.start()
    rig.tick()
    del rig.sdo["0x6080"]
    rig.tick()
    assert rig.calls==[0] and rig.r.state=="ABORTED"


@pytest.mark.parametrize("unit,value,pps",[("rpm",4,666),("pulse/s",300,300)])
def test_model_mapped_motor_velocity_offer(rig,unit,value,pps):
    from motorlab.automatic import offer
    from motorlab.fixtures import confirm
    r=rig.r
    ref=r.discovery["inventory"][0]
    # Simulate a model with a verified maximum-speed object.
    def scan(n,manual=""):
        obj=dict(raw_number=n,value=n,source="scanned",unit=unit,target="configured_limits.max_velocity")
        ref["details"]["sdo_objects"]["6080:00"]=obj
        r.preview.scanned["configured_limits"]=dict(max_velocity=dict(value=n,unit=unit,source="scanned",sdo="6080:00"))
        return offer(r.preview,r.discovery,feedback_rpm=manual)
    plan=scan(value)
    assert plan["feedback_peak_pps"]==pps
    assert plan["motion"]["max_velocity_pps"]==12
    with pytest.raises(Conflict,match="実測速度"):
        confirm(plan,dict(fixture_confirmed=True,limits_confirmed=True))
    confirm(plan,dict(fixture_confirmed=True,limits_confirmed=True,feedback_confirmed=True))
    assert scan(value,"0.5")["feedback_peak_pps"]==83
    assert scan(value,"10")["feedback_peak_pps"]==pps
    assert not scan(0)["motion"]
    assert scan(value+1)["feedback_peak_pps"]>pps


def test_partial_probe_direction():
    from motorlab.coarse import assess
    issue=dict(reason=14,valid=1,output_check=False,samples=1716,base=100,command=102,
               position=98,speed=-625,velocity_limit=12)
    signal=dict(resolution=10000,pre=1000,duration=2000,post=1000,amplitude=3)
    result=assess([],signal,4000,0,issue,False)
    assert not result["passed"] and result["delta_pulse"] is None
    assert result["partial"]["opposite_sign"] and result["partial"]["error_pulse"]==4
    assert "partial" not in assess([],signal,4000,0,dict(issue,valid=0),False)


def test_registered_feedback_with_quantized_probe_reaches_03(rig):
    r=rig.r
    p=r.auto_offer["motion"]
    fixture=dict(p,id="bench",name="mock",arm="a",hub="b",mounting="mock",
                 model_key=r.preview.model["key"],mass_g=1,radius_mm=1,max_load_g=2,
                 min_position_pulses=-p["budget"],max_position_pulses=p["budget"],
                 max_velocity_pps=800)
    (r.root/"fixtures.json").write_text(json.dumps([fixture]))
    rig.act("discover",fixture_id="bench")
    plan=r.auto_offer
    assert plan["motion"]==p and "sweep" not in plan and plan["feedback_peak_pps"]==800
    args=dict(auto_token=plan["token"],fixture_confirmed=True,limits_confirmed=True,isolation_confirmed=True)
    with pytest.raises(Conflict,match="実測速度"):
        rig.act("auto_start",**args)
    rig.act("auto_start",feedback_confirmed=True,**args)
    for _ in range(4):
        rig.tick()
    h=r.hw
    h.reader.join()
    # Synthetic continuation: stay at +2 pulses after three 625 pps frames.
    for i,row in enumerate(h.rows):
        h.rows[i]=(*row[:2],0 if i<1100 else 1 if i<1500 else 2 if i<2000 else 3,
                   2 if i>=1715 else 0,625 if 1716<=i<1719 else 0,*row[5:])
    rig.tick()
    rig.tick()
    assert r.automatic.active and r.automatic.label=="03 微小移動"
    assert r.automatic.coarse["passed"] and r.automatic.coarse["peak_pps"]==625
    assert h.meta["effective_limits"]["command_velocity_pps"]==12
    assert h.meta["effective_limits"]["max_following_pulses"]==3
    h.reader.join()


def manual_ready(b,monkeypatch):
    from motorlab import automatic
    monkeypatch.setattr(automatic,"probe_igh",workbench.probe_igh)
    b.act("auto_start",auto_token=b.r.auto_offer["token"],fixture_confirmed=True,
          limits_confirmed=True,manual_probe=True)
    for _ in range(6):
        b.tick()
    assert b.r.automatic.turn_phase=="ready" and b.calls==[0,1]


def test_manual_trace_requires_release_and_new_scan(rig,monkeypatch):
    from motorlab import handturn
    from motorlab.models import field
    b=rig
    manual_ready(b,monkeypatch)
    with pytest.raises(Conflict):
        b.act("manual_begin")
    positions=iter([0,10000])
    monkeypatch.setattr(handturn,"read_point",lambda report:dict(position=field(next(positions),"pulse","scanned")))
    values=iter([0,2,5,8])
    monkeypatch.setattr(handturn,"reader",lambda report:(
        lambda idx,dtype:next(values,10) if idx=="6064" else 625,lambda:33))
    b.act("manual_begin",manual_confirmed=True)
    batch=b.r.automatic
    for _ in range(100):
        if len(batch.trace.rows)>=3:
            break
        time.sleep(.01)
    b.tick()
    assert batch.view()["manual_live"]["speed"]==625
    with pytest.raises(Conflict):
        b.act("manual_end")
    b.act("manual_end",manual_confirmed=True)
    assert not batch.active and batch.termination=="manual_measured",batch.message
    folder=b.r.root/batch.id
    result=json.loads((folder/"handturn.json").read_text(encoding="utf8"))
    assert result["turn"]["feedback_per_turn"]["value"]==10000
    assert result["peak_abs_pps"]==625 and result["observed_min_delta_pulse"]==2
    assert (folder/"handturn.csv").is_file() and "02A 手回し測定" in (folder/"report.html").read_text(encoding="utf8")
    assert b.calls==[0,1]
    with pytest.raises(Conflict):
        b.act("auto_start")
    b.act("setup_reset")
    b.act("discover")
    assert b.r.auto_offer["motion"]["max_velocity_pps"]==12


@pytest.mark.parametrize("scenario",["lost","cancel","enabled"])
def test_manual_interrupted_no_restart(rig,monkeypatch,scenario):
    from motorlab import handturn
    manual_ready(rig,monkeypatch)
    r=rig.r
    monkeypatch.setattr(handturn,"read_point",lambda report:dict(position=dict(value=0)))
    def check():
        if scenario=="enabled":
            raise Conflict("運転許可OFF未確認")
        return 33
    monkeypatch.setattr(handturn,"reader",lambda report:(lambda idx,dtype:0,check))
    rig.act("manual_begin",manual_confirmed=True)
    trace=r.automatic.trace
    if scenario=="lost":
        r.last_seen-=5
        r.tick()
    elif scenario=="cancel":
        rig.act("auto_stop")
    else:
        trace.worker.join(1)
        rig.tick()
    assert not trace.worker.is_alive() and r.state=="ABORTED"
    assert not r.automatic.active and rig.calls==[0,1]


def test_speed_only_needs_independent_limit(rig):
    rig.act("discover",speed_only=True)
    plan=rig.r.auto_offer
    assert plan["motion"] is None
    with pytest.raises(Conflict,match="瞬時速度"):
        rig.start()
    assert rig.calls==[]


@pytest.mark.parametrize("trip",[False,True])
def test_speed_only_ladder(rig,trip):
    b=rig
    b.act("discover",speed_only=True,feedback_rpm="6")
    plan=b.r.auto_offer
    args=dict(auto_token=plan["token"],fixture_confirmed=True,limits_confirmed=True,
              feedback_confirmed=True,sweep_confirmed=True)
    with pytest.raises(Conflict):
        b.act("auto_start",manual_probe=True,**args)
    b.act("auto_start",**args)
    batch=b.r.automatic
    assert batch.route==[1,2,3,6,7,10]
    for _ in range(90):
        if not batch.active:
            break
        b.tick()
        h=b.r.hw
        if batch.probing and h.process:
            h.reader.join()
            for i,row in enumerate(h.rows):
                h.rows[i]=(*row[:2],0 if i<1100 else 1 if i<1500 else 2 if i<2000 else 3,
                           2 if i>=1715 else 0,625 if 1716<=i<1719 else 0,*row[5:])
        if trip and batch.step==10 and h.process and len(batch.adaptive.speed_trials)==2:
            h.process.code=14
    assert not batch.active
    assert batch.coarse["passed"]
    assert [x["pps"] for x in batch.ladder]==[3,4,6,9,13,19,28,29]
    assert set(int(x["label"][:2]) for x in batch.history)==set(batch.route)
    assert batch.view()["motor_max_rpm"] is None
    assert b.r.hw.profile["max_velocity_pps"]==12
    if trip:
        assert batch.termination=="interrupted" and batch.adaptive.best_speed["target_pps"]==3
        assert len(batch.adaptive.speed_trials)==2
    else:
        assert batch.termination=="speed_range_complete"
        assert batch.adaptive.best_speed["target_pps"]==plan["sweep"]["top"]
        assert len(batch.adaptive.speed_trials)==2*len(batch.ladder)
        assert "2走確認" in (b.r.root/batch.id/"report.html").read_text(encoding="utf8")


def test_probe_first_change_excludes_stop_trace():
    from motorlab.coarse import first_change
    rows=[(i,i*1000000,-9858+(i>=1260),-9858) for i in range(1758)]
    issue=dict(reason=14,valid=1,base=-9858,samples=1758,position=-9856)
    assert first_change(rows,issue,0)==dict(cycles=498,elapsed_ms=498,estimated=True,delta_pulse=2)
    assert first_change(rows,dict(issue,valid=0),0) is None
    assert first_change(rows,None,0) is None
    rows[-1]=(1757,1757000000,-9855,-9856)
    assert first_change(rows,issue,0)==dict(cycles=497,elapsed_ms=497,estimated=False,delta_pulse=2)
    assert first_change(rows[:-2]+rows[-1:],issue,0) is None


def test_fresh_characterization(rig,monkeypatch,tmp_path):
    from motorlab import models
    import shutil
    root=tmp_path/"driver"
    root.mkdir()
    for file in models.MODELS.glob("*.json"):
        if not file.name.endswith("_Model.json"):
            shutil.copyfile(file,root/file.name)
    monkeypatch.setattr(models,"MODELS",root)
    monkeypatch.setenv("MOTORLAB_DEVICE_PROFILE",str(tmp_path/"broken.json"))
    (tmp_path/"broken.json").write_text("{")
    b=rig
    b.act("discover",characterize=True)
    assert "feedback_peak_pps=null" in b.r.auto_offer["guidance"]
    with pytest.raises(Conflict):
        b.start()
    b.act("discover",characterize=True,feedback_rpm="6")
    plan=b.r.auto_offer
    assert plan["probe_pulses"]==3 and plan["motion"]["max_following_pulses"]==6
    assert plan["motor_velocity"]["pps"] is None and plan["feedback_peak_pps"]==1000
    b.act("auto_start",auto_token=plan["token"],fixture_confirmed=True,limits_confirmed=True,
          feedback_confirmed=True,sweep_confirmed=True)
    batch=b.r.automatic
    for _ in range(130):
        if not batch.active:
            break
        b.tick()
    assert batch.completed,batch.message
    assert len(batch.probe_results)==2 and batch.main_amplitude==6
    starts=[x["conditions"] for x in batch.history if x["label"]=="02B 最小起動速度探索"]
    assert [c["target_pulse"] for c in batch.probe_results]==[6,3]
    assert [(s["rate"],s["rise"],s["duration"]) for s in starts]==[(6,1000,2300),(3,1000,3000),(3,1000,3000)]
    stable=[x["conditions"]["rate"] for x in batch.history if "最小安定" in x["label"]]
    assert stable==[6,3,3]
    assert batch.adaptive.minimum["start"]==batch.adaptive.minimum["stable"]==3
    labels=[x["label"] for x in batch.history]
    before=labels[:labels.index("03 微小移動")]
    assert any("段階昇速" in x for x in before) and any("加減速" in x for x in before)
    assert labels[-1].startswith("18")
    folder=b.r.root/batch.id
    assert (folder/"TLC57-E_Model.json").exists()
    assert (folder/"reference.json").exists()
    assert batch.adaptive.best_speed["target_pps"]==plan["sweep"]["top"]
    assert batch.view()["motor_max_rpm"] is None
    assert "TRACKING_LIMIT" not in (folder/"summary.json").read_text(encoding="utf8")


def test_auto_following_feedback_caps(rig):
    from motorlab.automatic import offer
    r=rig.r
    rig.act("discover",characterize=True,feedback_rpm="6")
    h=r.preview
    h.scanned.setdefault("configured_limits",{})["following_error"]=dict(source="scanned",unit="pulse",value=5)
    def propose():
        return offer(h,r.discovery,feedback_rpm="6",characterize=True)
    assert propose()["motion"]["max_following_pulses"]==5
    fixture=dict(r.auto_offer["motion"],max_following_pulses=4,model_key=h.model["key"],
                 min_position_pulses=-10000,max_position_pulses=10000,max_velocity_pps=1000)
    assert offer(h,r.discovery,fixture,characterize=True)["motion"]["max_following_pulses"]==4
    h.scanned["configured_limits"]["following_error"]["value"]=2
    assert propose()["motion"] is None


@pytest.mark.parametrize("case",["returned","still","repeated","reverse","inconsistent","guard"])
def test_probe_ladder(rig,case):
    b=rig
    b.act("discover",characterize=True,feedback_rpm="6")
    plan=b.r.auto_offer
    assert plan["probe_steps"]==[6,3,5]
    b.act("auto_start",auto_token=plan["token"],fixture_confirmed=True,limits_confirmed=True,
          feedback_confirmed=True,sweep_confirmed=True)
    for _ in range(4):
        b.tick()
    h=b.r.hw
    batch=b.r.automatic
    def sample(mode):
        h.reader.join()
        for i,row in enumerate(h.rows):
            x=v=0
            if mode in ("returned","repeated","reverse"):
                x=-2 if 1487<=i<(4000 if mode=="reverse" else 1550) else 0
                v=-625 if 1487<=i<1490 else 625 if 1550<=i<1553 else 0
            if mode=="inconsistent" and 1500<=i<1510:
                v=625
            # The generic stub jumps directly to target. Model the probe ramp instead.
            cmd=round(h.profile["move_pulses"]*min(1,max(0,(i-1000)/1000)))
            h.rows[i]=(*row[:2],cmd,x,v,*row[5:])
        b.tick()
        b.tick()
    assert h.profile["move_pulses"]==6
    if case=="guard":
        sample("still")
        assert not batch.active and "偏差上限" in batch.message
        return
    b.tick()
    b.tick()
    assert h.profile["move_pulses"]==3
    sample(case)
    if case in ("reverse","inconsistent"):
        assert not batch.active and b.calls==[0,1,2,2]
        return
    assert batch.active and h.profile["move_pulses"]==5,batch.message
    if case=="repeated":
        sample(case)
        assert not batch.active and "逆方向" in batch.message
        return
    if case=="still":
        sample("still")
    else:
        b.tick()
        b.tick()
    assert batch.active and not batch.probing,batch.message
    assert batch.main_amplitude==6
    for _ in range(130):
        if not batch.active:
            break
        b.tick()
    assert batch.completed,batch.message
    data=json.loads((b.r.root/batch.id/"Preliminary_Model.json").read_text(encoding="utf8"))
    assert data["min_passing_probe_pulse"]==(6 if case=="still" else 5)
    assert not data["probe_results"][1]["passed"]


def test_start_guard_at_equality(rig):
    b=rig
    b.act("discover",characterize=True,feedback_rpm="6")
    b.act("auto_start",auto_token=b.r.auto_offer["token"],fixture_confirmed=True,
          limits_confirmed=True,feedback_confirmed=True,sweep_confirmed=True)
    batch=b.r.automatic
    for _ in range(8):
        b.tick()
    h=b.r.hw
    assert h.series["recipe"]=="start"
    h.reader.join()
    for i in (3427,3428):
        row=h.rows[i]
        h.rows[i]=(*row[:3],row[2]-6,*row[4:])
    b.tick()
    assert not batch.active and batch.failure_class=="GUARD_LIMIT"
    assert h.exit_code==0 and "該当 2 点" in batch.message
    assert batch.drive_status["state"]=="NO_FAULT"
    folder=b.r.root/batch.id
    assert json.loads((folder/"summary.json").read_text(encoding="utf8"))["drive_status"]==batch.drive_status
    assert batch.drive_status["label"] in (folder/"report.html").read_text(encoding="utf8")
    assert batch.history[-1]["following_guard"]==dict(peak_pulse=6,limit_pulse=6,
        first_seq=3427,last_seq=3428,samples=2,end_error_pulse=0)


def test_descending_start_midpoint(rig):
    b=rig
    b.act("discover",characterize=True,feedback_rpm="6")
    b.act("auto_start",auto_token=b.r.auto_offer["token"],fixture_confirmed=True,
          limits_confirmed=True,feedback_confirmed=True,sweep_confirmed=True)
    batch=b.r.automatic
    for _ in range(8):
        b.tick()
    h=b.r.hw
    h.reader.join()
    # One pulse of following error at the upper point. The lower trial
    # remains within one feedback increment of that error.
    for i,row in enumerate(h.rows):
        h.rows[i]=(*row[:3],max(0,row[2]-1),*row[4:])
    b.tick()
    b.tick()
    assert h.series["recipe"]=="start" and h.signal["rate"]==3
    h.reader.join()
    for i,row in enumerate(h.rows):
        # A 3 pulse/s ramp ending at 6 pulses, response below 3 pulses.
        cmd=round(6*min(1,max(0,(i-1000)/3000)))
        h.rows[i]=(*row[:2],cmd,min(2,cmd),*row[4:])
    for _ in range(6):
        b.tick()
    assert batch.active,batch.message
    h.reader.join()
    starts=[x for x in batch.history if x["label"]=="02B 最小起動速度探索"]
    assert [x["conditions"]["rate"] for x in starts]==[6,3,5,5]
    assert starts[-1]["metrics"]["minimum_confirmed"]==5
    assert batch.adaptive.minimum["start"]==5
    assert h.series["recipe"]=="stable" and min(p["point"] for p in h.series["plans"])>=5


def test_one_turn_auto(rig):
    b=rig
    b.act("discover",characterize=True,one_rev=True,feedback_rpm="6")
    assert b.r.auto_offer["motion"] is None and "20000" in b.r.auto_offer["reason"]
    b.act("discover",characterize=True,one_rev=True,feedback_rpm="1500")
    plan=b.r.auto_offer
    assert plan["probe_steps"]==[10000,5000,2500,1250,625,312,156,78,39,19,9,6,3,5]
    assert plan["motion"]["budget"]>20000
    assert plan["upper_first"] and plan["sweep"]["top"]==29
    args=dict(auto_token=plan["token"],fixture_confirmed=True,limits_confirmed=True,
              feedback_confirmed=True,sweep_confirmed=True)
    with pytest.raises(Conflict,match="1回転"):
        b.act("auto_start",**args)
    b.act("auto_start",turn_confirmed=True,**args)
    batch=b.r.automatic
    for _ in range(180):
        if not batch.active:
            break
        b.tick()
    assert batch.completed,batch.message
    assert [c["target_pulse"] for c in batch.probe_results]==plan["probe_steps"][:-1]
    assert batch.main_amplitude==6
    def result(label):
        run=next(x["run"] for x in batch.history if x["label"]==label)
        return json.loads((b.r.root/run/"result.json").read_text(encoding="utf8"))
    assert result("02 現在位置保持")["effective_limits"]["max_velocity_pps"]==12
    first=result("02B 粗チェック")
    rates=[29,28,19,13,9,6,4,3]
    assert [x["target_pps"] for x in batch.adaptive.speed_trials]==[n for n in rates for _ in range(2)]
    assert batch.adaptive.best_speed["target_pps"]==29
    assert batch.history[3]["label"]=="02B 最高安定速度探索（上端から）"
    assert batch.history[3+2*len(rates)]["conditions"]["amplitude"]==5000
    assert first["target_count"]==32000 and first["signal"]["rise"]==15000
    assert first["signal"]["amplitude"]==10000 and first["signal"]["accel"]==60000
    assert first["effective_limits"]["max_travel_pulses"]==10006
    assert result("03 微小移動")["effective_limits"]["max_travel_pulses"]==109


def test_drive_diagnostics():
    def row(i,sw=0x1237,err=0,wkc=3):
        return (i,i*1000000,0,0,0,sw,8,err,wkc,0)
    report=hardware.drive_report
    assert report([row(0,0x208),row(1)],None,0,2)["state"]=="FAULT"
    assert report([row(0,err=42)],None,0,1)["error_code"]==42
    warning=report([row(0,0x12b7),row(1)],None,0,2)
    assert warning["state"]=="NO_FAULT" and warning["warning"]
    assert report([row(0,wkc=0)],None,0,1)["state"]=="UNKNOWN"
    assert report([row(0)],None,0,2)["state"]=="UNKNOWN"
    assert report([row(0)],None,12,1)["state"]=="UNKNOWN"
    issue=dict(valid=1,statusword=0x1237,error_code=0)
    assert report([],issue,14,4000)["state"]=="NO_FAULT"
    assert report([],dict(issue,statusword=0x208),70,4000)["state"]=="FAULT"
    assert report([],dict(issue,valid=0),14,4000)["state"]=="UNKNOWN"
