import json
import numpy as np
import pytest
from motorlab.characterize import build, analyze, evaluate, choices
from motorlab.hardware import Hardware
from motorlab.models import active_model, field
from motorlab.runner import Conflict

CONFIG=dict(pre=300,duration=4000,post=300,rise=200,window=10,amplitude=100,
            rate=1000,f0_mhz=2000,f1_mhz=6000,cycles=2,tolerance=20,score=90,approved=True)


@pytest.fixture
def hw(monkeypatch):
    monkeypatch.delenv("MOTORLAB_DEVICE_PROFILE",raising=False)
    h=Hardware()
    h.passed=2
    h.ref={"asset":"unit-A"}
    h.profile.update(pulses_per_rev=1000,move_pulses=10,max_travel_pulses=10000,max_velocity_pps=20000,
                     max_following_pulses=20,allow_enable=True,allow_characterization=True,
                     min_position_pulses=-20000,max_position_pulses=20000,max_acceleration_pps2=1000000)
    h.rest_reference=dict(span=1)
    h.scanned=dict(mode_mask=165,resolution=dict(command_per_rev=field(1000,"pulse/rev","scanned"),
                                   encoder_per_rev=field(4000,"counts/rev","scanned")),
                   drive_parameters=dict(loop_mode=field(2,"code","scanned")))
    return h


def test_all_plans(hw):
    points=dict(rate=[500,1000],rise=[100,200],amplitude=[1,2],f0_mhz=[1000,2000])
    for c in choices(hw.model):
        plan=build(hw,CONFIG|dict(key=c["key"],points=points.get(c["sweep"],[])),0)
        assert plan["shape"]==c["shape"]
        assert len(plan["plans"])==(2 if c["sweep"] or c["key"]=="identify" else 1)
    for bad in (dict(approved=False),dict(duration=60000),dict(window=0)):
        with pytest.raises(Conflict):
            build(hw,CONFIG|bad|dict(key="latency"),0)
    hw.profile["allow_characterization"]=False
    with pytest.raises(Conflict):
        build(hw,CONFIG|dict(key="latency"),0)


def rows(u,y):
    return [(i,i*1000000,float(x),float(v),0,39,8,0,3,1) for i,(x,v) in enumerate(zip(u,y))]


def test_detection(hw):
    seq=build(hw,CONFIG|dict(key="latency"),0)
    u=np.zeros(4600)
    u[301:]=100
    y=np.zeros_like(u)
    y[302]=4
    assert analyze(seq,rows(u,y))["rotation_detected"] is False
    y[330:]=100
    assert analyze(seq,rows(u,y))["start_delay_s"]==pytest.approx(.029)
    u[301:]=1
    assert analyze(seq,rows(u,np.zeros_like(y)))["rotation_detected"] is None


def test_independent_fit(hw):
    seq=build(hw,CONFIG|dict(key="identify"),0)
    for i in range(2):
        seq["index"]=i
        t=np.arange(4000)/1000
        u=np.zeros(4600)
        u[300:4300]=100*np.sin(2*np.pi*((6-4*(1-i))*t+(.5-i)*t*t))
        y=np.zeros_like(u)
        for k in range(1,len(u)):
            y[k]=.8*y[k-1]+.2*u[k-1]
        meta=dict(run_id=str(i))
        result=active_model()["identified_model"]
        evaluate(meta,rows(u,y),result,seq)
        json.dumps(seq,allow_nan=False)
    assert meta["identification_status"]=="VALIDATED"
    assert result["validation"]["value"]["training"]=="0"
    assert result["validation"]["value"]["validation"]=="1"
    assert result["gain"]["value"]==pytest.approx(1)
    rejected=active_model()["identified_model"]
    meta=dict(run_id="different")
    evaluate(meta,rows(u,y*.2),rejected,seq)
    assert meta["identification_status"]=="REJECTED"
    assert rejected["gain"]["value"] is None
    assert rejected["validation"]["value"]["passed"] is False


def test_ramp_sine_and_preconditions(hw):
    seq=build(hw,CONFIG|dict(key="slow"),0)
    x=np.clip(np.arange(4600)-300,0,4000)
    u=np.where(x<200,x*x/400,np.where(x>3800,3800-(4000-x)**2/400,x-100))
    data=analyze(seq,rows(u,u))
    assert data["stable"] is True and data["mean_pps"]==pytest.approx(1000)
    seq=build(hw,CONFIG|dict(key="sine"),0)
    u=np.sin(np.arange(4600)*.004*np.pi)*100
    data=analyze(seq,rows(u,u*.5))
    assert data["gain"]==pytest.approx(.5)
    hw.scanned["mode_mask"]=0
    with pytest.raises(Conflict):
        build(hw,CONFIG|dict(key="enable"),0)
    hw.scanned["mode_mask"]=165
    hw.profile["min_position_pulses"]=None
    with pytest.raises(Conflict):
        build(hw,CONFIG|dict(key="enable"),0)


def test_motion_candidates_and_approval(hw):
    from motorlab.characterize import suggested_conditions
    hw.session_hold=True
    hw.passed=1
    hw.profile.update(move_pulses=None,pulses_per_rev=10000)
    hw.scanned["resolution"]["command_per_rev"]["value"]=10000
    hw.hold_result=dict(position=-3003,span=1,limits=[1000,10000,10000],run_id="hold")
    suggested=hw.motion_candidate()
    values=suggested["values"]
    assert values["move_pulses"]==3 and values["max_following_pulses"]==4
    assert values["min_position_pulses"]==-4003 and values["max_position_pulses"]==-2003
    assert not hw.session_motion
    # Limiter removed: only an unapproved or zero move is rejected.
    for change in (dict(approved=False),dict(move_pulses=0)):
        with pytest.raises(Conflict):
            hw.apply_motion(values|dict(approved=True)|change,dict(serial="0"))
    hw.apply_motion(values|dict(approved=True,allow_characterization=True),dict(serial="0"))
    assert hw.session_motion and not hw.session_hold
    assert hw.move_signal()["amplitude"]==3
    assert hw.experiment_problem()
    hw.passed=2
    drafts=suggested_conditions(hw)
    assert "enable" in drafts and "step" in drafts and "sine" in drafts
    assert "score" not in drafts["identify"] and "tolerance" not in drafts["stable"]
    for key,v in drafts.items():
        recipe=next(c for c in choices(hw.model) if c["key"]==key)
        cfg=dict(v,key=key,score=90,tolerance=10,approved=True)
        if recipe["sweep"]:
            cfg["points"]=list(map(int,cfg.pop(recipe["sweep"]).split(",")))
        build(hw,cfg,0)
    hw.hold_result["limits"]=[2,10,10]
    # Limiter removed: small hold limits no longer block the move.
    assert "error" not in hw.motion_candidate()
    assert hw.motion_candidate()["values"]["max_following_pulses"]>=1


def test_second_order_chirp_comparison(hw):
    seq=build(hw,CONFIG|dict(key="identify"),0)
    for i in range(2):
        seq["index"]=i
        t=np.arange(4000)/1000
        u=np.zeros(4600)
        u[300:4300]=100*np.sin(2*np.pi*((2+4*i)*t+(.5-i)*t*t))
        y=np.zeros_like(u)
        for k in range(3,len(y)):
            y[k]=1.94*y[k-1]-.945*y[k-2]+.005*u[k-3]
        meta=dict(run_id=str(i))
        result=active_model()["identified_model"]
        evaluate(meta,rows(u,y),result,seq)
    assert meta["identification_status"]=="VALIDATED"
    assert result["validation"]["value"]["selected"]=="second_order"
    assert result["gain"]["value"]==pytest.approx(1)
    assert result["state_space"]["value"]["input_delay_samples"]==2
    assert result["time_constant"]["value"] is None
    assert 0<result["damping_ratio"]["value"]<1
    assert result["natural_frequency"]["value"]>0
    json.dumps(result,allow_nan=False)
