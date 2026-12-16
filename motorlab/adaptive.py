"""Bounded search using only observations from the current batch."""
from copy import deepcopy
import math
import json
from .models import MODELS
import time

from .characterize import build, choices, validate_plan
from .runner import Conflict

SEARCH={"step":"rotation_detected","start":"rotation_detected","stable":"stable"}
# No budget: extra points and total time are unlimited.
MAX_EXTRA=math.inf
MAX_SECONDS=math.inf
SPEED_STAGES=5


def sweep_offer(rev,enc,peak,travel,accel):
    # The existing ramp has 1 s slopes, three windows of at least ten
    # encoder counts each, and a 100 ms minimum window. Allow rounding
    # up by 1 ms per window and reserve one feedback increment.
    q=(rev+enc-1)//enc
    room=travel-1-q
    bounds={"瞬時速度と安定判定の余裕":(10*peak-1)//11,
            "1秒の加減速":accel,
            "移動上限と定速観測時間":min((travel-1)//3,room*10//13,
                                      (room*enc-30*rev)*1000//(1003*enc))}
    constraint=min(bounds,key=bounds.get)
    top=bounds[constraint]
    rates=speed_rates(q,peak,top)
    if not rates or rates[-1]!=top or top<=4*q:
        return None
    return dict(top=top,peak=peak,stages=len(rates),constraint=constraint)


def speed_rates(start,limit,ceiling=None):
    # Keep the full +10% stability band strictly below the trip threshold.
    top=(10*limit-1)//11
    if ceiling is not None:
        top=min(top,ceiling)
    if not start or start>top:
        return []
    rates=[start]
    stages=SPEED_STAGES if ceiling is None else 100
    while rates[-1]<top and len(rates)<stages:
        rates.append(min(top,rates[-1]+max(1,rates[-1]//2)))
    return rates


def procedure():
    # Timing and evaluation settings, never a source of drive ratings.
    p=json.loads((MODELS/"procedure.json").read_text(encoding="utf8"))
    if not isinstance(p,dict) or set(p)!={"min_window_ms","validation_r2_percent","acceleration_rise_divisors"}:
        raise Conflict("procedure.json の項目が不正です。")
    for key,lo,hi in (("min_window_ms",100,500),("validation_r2_percent",1,100)):
        if type(p[key]) is not int or not lo<=p[key]<=hi:
            raise Conflict(f"procedure.json {key}={p[key]} 条件 {lo}〜{hi}")
    ds=p["acceleration_rise_divisors"]
    if (not isinstance(ds,list) or not 2<=len(ds)<=6 or
            any(type(n) is not int or not 1<=n<=6 for n in ds) or ds!=sorted(set(ds),reverse=True)):
        raise Conflict(f"procedure.json acceleration_rise_divisors={ds} 条件 1〜6 の異なる整数を降順で2個以上")
    return p


class Adaptive:
    def __init__(self,sweep=None,settings=None):
        self.settings=settings or procedure()
        self.sweep=sweep
        self.minimum={}
        self.extra=0
        self.deadline=time.monotonic()+MAX_SECONDS
        self.reason="今回のスキャンに基づく静止確認"
        self.observed={}
        self.extended_identification=False
        self.speed_trials=[]
        self.stable_increment=None
        self.best_speed=None
        self.speed_end=None
        self.tracking_loss=None
        # Operator-specified test speeds (pulse/s); None = derive from this batch.
        self.min_pps=None
        self.max_pps=None
        self.rpm_checks=[]

    def conditions(self,h,c,*,upper_first=False):
        key=c["key"]
        cfg=dict(h.suggestions[key],key=key,approved=True,tolerance=10,score=self.settings["validation_r2_percent"])
        self.reason="03の確認済み移動量と承認範囲内で信号生成"
        if c["sweep"]:
            points=[int(x) for x in cfg.pop(c["sweep"]).split(",")]
            if key=="accel":
                points=sorted({h.move_signal()["rise"]//n for n in self.settings["acceleration_rise_divisors"]})
            if key in SEARCH:
                floor=max(h.rest_reference["span"]+1,h.motion_candidate()["values"]["move_pulses"])
                if key=="step":
                    points=[p for p in points if p>=floor]
                if key=="stable":
                    # At least ten feedback counts per 10% speed window.
                    points=[p for p in points if p>=max(floor,self.minimum.get("start",floor))]
                    if len(points)<2:
                        points=sorted(set([floor,h.profile["move_pulses"]]))
                    self.reason="起動探索と分解能から定速観測時間を決定"
            if key=="speed":
                start=(h.motion_candidate()["values"]["move_pulses"] if upper_first
                       else self.minimum.get("stable"))
                if self.min_pps:
                    start=self.min_pps
                if self.sweep:
                    points=speed_rates(start,self.sweep["peak"],self.sweep["top"])
                else:
                    points=speed_rates(start,h.profile["max_velocity_pps"])
                if len(points)<2:
                    self.speed_end="安定速度未確定または承認範囲内に昇速余地なし"
                    raise Conflict(self.speed_end)
                self.reason=("1回転確認済み。承認した定速上端から各2走ずつ降速" if upper_first else
                             "今回の最低安定速度から2走ずつ確認して段階昇速")
            if key=="rpm_check":
                low=self.min_pps or self.minimum.get("stable") or self.minimum.get("start")
                high=self.max_pps or (self.best_speed or {}).get("target_pps")
                if not low or not high or low>=high:
                    raise Conflict("最低・最高rpmを確認できません（工程00で指定してください）。")
                points=[int(low),int(high)]
                cfg["rise"]=max(cfg["rise"],1000)
                cfg["window"]=max(cfg["window"],self.settings["min_window_ms"])
                cfg["pre"]=max(cfg["pre"],cfg["window"])
                cfg["post"]=max(cfg["post"],cfg["window"])
                self.reason="指定した最低・最高rpmで定速回転を確認"
            cfg["points"]=points
        if key in ("latency","reverse","repeat") and "step" in self.minimum:
            cfg["amplitude"]=self.minimum["step"]
            self.reason="今回再現した最小移動量で応答を測定"
        if key in ("slow","stop","accel"):
            cfg["rate"]=self.minimum.get("stable",self.minimum.get("start",cfg["rate"]))
            self.reason="今回の安定速度・起動速度を優先し、未確定なら03由来の範囲を使用"
        if key=="accel" and self.observed.get("mean_pps"):
            cfg["rate"]=min(cfg["rate"],max(1,math.ceil(self.observed["mean_pps"])))
            self.reason="今回の実測速度と起動探索値で加減速試験を制限"
        return cfg

    def longer_chirp(self,h):
        s=h.series
        m=s["results"][-1]
        if (self.extended_identification or self.extra+2>MAX_EXTRA or
                time.monotonic()>=self.deadline or not m["timing_valid"] or
                m["rotation_detected"] is not True):
            return False
        # Only after normal stop and adequate response. Never raise amplitude.
        cfg=dict(s["config"],duration=2*s["config"]["duration"])
        try:
            extended=build(h,cfg,h.signal["serial"])
        except Conflict:
            return False
        self.extended_identification=True
        self.extra+=2
        self.reason="応答あり・モデル未確定。振幅を維持して観測時間を延長"
        h.series=extended
        h.run_id=None
        h.rows=[]
        return True

    def tune_start(self,h,p):
        # Ramp distance = rate * (duration - rise). Shorten the cruise only:
        # preserve acceleration and at least three complete analysis windows.
        s=h.series
        rate=p["point"]
        rise=p["signal"]["rise"]
        window=s["config"]["window"]
        minimum=2*rise+3*window
        duration=max(minimum,rise+1000*s["probe_distance"]//rate)
        if duration>=p["signal"]["duration"]:
            return
        recipe=next(c for c in choices(h.model) if c["key"]=="start")
        cfg=dict(s["config"],duration=duration,rate=rate,points=[])
        tuned=validate_plan(h,dict(recipe,sweep=None),cfg,p["signal"]["serial"])
        p.update(tuned["plans"][0],point=rate)

    def tune(self,h):
        s=h.series
        if s["recipe"] in ("stable","speed","rpm_check"):
            # Each rate gets its own duration. Revalidate the entire signal.
            for p in s["plans"]:
                rate=p["point"]
                span=math.ceil(10000*h.profile["pulses_per_rev"]/(rate*s["encoder"]))
                span=max(span,s["config"]["window"],self.settings["min_window_ms"])
                cfg=dict(s["config"],duration=2*p["signal"]["rise"]+3*span)
                # Validate this point directly without assuming its neighbours fit.
                recipe=next(c for c in choices(h.model) if c["key"]==s["recipe"])
                cfg.update(rate=rate,points=[])
                tuned=validate_plan(h,dict(recipe,sweep=None),cfg,p["signal"]["serial"])
                p.update(tuned["plans"][0],point=rate,speed_window=span)
        if s["recipe"]=="speed":
            s["plans"]=[trial for p in s["plans"] for trial in (p,deepcopy(p))]
        if s["recipe"]=="accel":
            s["plans"].reverse()  # long rise first, then higher acceleration

    def record_tracking(self,h,m):
        # Only a complete, normally stopped ramp can indicate tracking loss.
        # A guard trip or a single instantaneous velocity sample cannot.
        if h.series.get("upper_first") and m.get("max_position_change_pulse"):
            self.stable_increment=max(self.stable_increment or 0,m["max_position_change_pulse"])
        if not self.stable_increment or not m.get("plateau_s"):
            raise Conflict("今回の定速区間の位置変化幅と観測時間を確認できません。")
        increment=max(self.stable_increment,m["max_position_change_pulse"])
        target=m["point"]
        margin=target*h.series["config"]["tolerance"]/100
        elapsed=m["plateau_s"]
        measured=m["plateau_delta_pulse"]/elapsed
        trial=dict(run=m["run_id"],target_pps=target,measured_pps=measured,
                   deviation_pct=100*(measured-target)/target,
                   position_change_pulse=increment,observation_s=elapsed,
                   required_s=increment/margin,peak_pps=h.summary["speed"],
                   error_pulse=m["peak_error_pulse"],confirmed=False)
        self.speed_trials.append(trial)
        windows=m["window_pps"]
        if (m["stable"] is False and m["rotation_detected"] is True and
                len(windows)>=3 and elapsed*margin>=increment and
                measured>0 and measured+increment/elapsed<target-margin and
                all(0<=v<target-margin for v in windows)):
            rev=h.profile["pulses_per_rev"]
            self.tracking_loss=dict(run=m["run_id"],target_rpm=target*60/rev,
                                    measured_rpm=measured*60/rev,deviation_pct=trial["deviation_pct"],
                                    last_stable_target_rpm=self.best_speed["target_rpm"] if self.best_speed else None)
            self.speed_end="定速区間全体で指令より遅く、全判定窓で速度不足を検出。昇速終了"
            raise Conflict(self.speed_end)
        return trial

    def observe(self,h):
        s=h.series
        if not s:
            return
        key=s["recipe"]
        m=s["results"][-1]
        # Limiter removed: cycle timing and following error are recorded only.
        error=m["peak_error_pulse"]
        if key=="rpm_check":
            rev=h.profile["pulses_per_rev"]
            mean=m.get("mean_pps")
            self.rpm_checks.append(dict(run=m["run_id"],target_pps=m["point"],target_rpm=m["point"]*60/rev,
                                        measured_pps=mean,measured_rpm=mean*60/rev if mean is not None else None,
                                        speed_std_pps=m.get("speed_std_pps"),stable=m.get("stable"),
                                        rotated=m.get("rotation_detected"),peak_error_pulse=error))
            self.reason="最低・最高rpmの定速回転を記録"
            return
        if len(s["results"])>1:
            prev=s["results"][-2]
            if ((prev["rotation_detected"] is True and m["rotation_detected"] is False and
                    (m["point"] is None or m["point"]>=prev["point"])) or
                    error>prev["peak_error_pulse"]+m["threshold_pulse"]):
                raise Conflict("応答低下を検出。探索を終了しました。")
        if m["rotation_detected"] is True:
            for metric in ("mean_pps","measured_accel_pps2","measured_decel_pps2"):
                if m.get(metric) is not None:
                    self.observed[metric]=max(self.observed.get(metric,0),abs(m[metric]))
        if key=="speed":
            trial=self.record_tracking(h,m)
            if m.get("stable") is not True or m.get("rotation_detected") is not True:
                self.speed_end="安定回転を確認できないため昇速終了"
                raise Conflict(self.speed_end)
            target=m["point"]
            margin=target*s["config"]["tolerance"]/100
            measured=trial["measured_pps"]
            if trial["observation_s"]<trial["required_s"] or abs(measured-target)>margin:
                self.speed_end="定速部全体の位置差と観測時間から速度を確認できないため昇速終了"
                raise Conflict(self.speed_end)
            if s["index"]%2==0:
                self.reason="同じ回転数で再現性を確認"
                return
            last=s["results"][-2]
            rate=m["point"]
            if (last["point"]!=rate or last.get("stable") is not True or
                    abs(last["mean_pps"]-m["mean_pps"])>rate*s["config"]["tolerance"]/100):
                self.speed_end="定速区間の再現性不足"
                raise Conflict(self.speed_end)
            prior=self.speed_trials[-2]
            if abs(prior["measured_pps"]-measured)>margin:
                self.speed_end="定速部全体の位置差から求めた2走の速度が許容差を超えました"
                raise Conflict(self.speed_end)
            prior["confirmed"]=trial["confirmed"]=True
            rev=h.profile["pulses_per_rev"]
            mean=(last["mean_pps"]+m["mean_pps"])/2
            if not self.best_speed or rate>self.best_speed["target_pps"]:
                self.best_speed=dict(target_pps=rate,target_rpm=rate*60/rev,
                                     measured_pps=mean,measured_rpm=mean*60/rev,
                                     runs=[last["run_id"],m["run_id"]])
            self.reason=("2走の安定を確認。次の低い速度へ" if s.get("upper_first") else
                         "2走の安定を確認。承認範囲内の次の速度へ")
            if s["index"]+1==len(s["plans"]):
                self.speed_end="試験範囲の上端まで追従。追従限界は未検出"
            return
        if key not in SEARCH:
            return
        flag=SEARCH[key]
        value=m["point"]
        if any(r["point"]==value and r[flag] is True for r in s["results"][:-1]) and m[flag] is not True:
            raise Conflict("同一条件で動作を再現できないため探索を終了しました。")
        if s.get("descending") and s["index"]+1<len(s["plans"]):
            self.reason="粗い条件の計測完了。小さい側の応答を確認"
            return
        if s.get("descending") and m[flag] is not True:
            # A lower point may be below the response threshold. Bracket it
            # with a measured pass; never record a missing point as success.
            passed=[r["point"] for r in s["results"] if r[flag] is True]
            if not passed or self.extra>=MAX_EXTRA or time.monotonic()>=self.deadline:
                raise Conflict("再現確認できる探索点がありません。")
            upper=min(passed)
            if key=="start" and not s.get("refined") and upper-value>1 and self.extra+2<=MAX_EXTRA:
                mid=(upper+value+1)//2
                trial=build(h,dict(s["config"],points=[mid,upper]),h.signal["serial"])["plans"][0]
                self.tune_start(h,trial)
                s["refined"]=True
                self.reason=f"起動未検出と検出点の中間 {mid} pulse/s を確認"
            else:
                trial=deepcopy(next(p for p in s["plans"] if p["point"]==upper))
                self.reason=f"小さい側は未検出。応答した {upper} pulse/s を再確認"
            s["plans"].append(trial)
            self.extra+=1
            return
        if m[flag] is not True:
            self.reason="正常終了。検出未確定のため次の粗探索点へ"
            return
        prior=[r for r in s["results"][:-1] if r["point"]==value]
        if prior:
            if all(r[flag] is True for r in prior):
                self.minimum[key]=value
                if key=="stable":
                    self.stable_increment=max(r["max_position_change_pulse"] for r in [*prior,m])
            self.reason="再現確認終了。後続の粗探索を省略"
            del s["plans"][s["index"]+1:]
            return
        if self.extra>=MAX_EXTRA or time.monotonic()>=self.deadline:
            self.reason="追加計測の予算到達"
            return
        trial=deepcopy(s["plans"][s["index"]])
        lower=[r["point"] for r in s["results"] if r[flag] is False and r["point"]<value]
        if not s.get("descending") and lower and value-max(lower)>1 and key!="stable" and not s.get("refined") and self.extra+2<=MAX_EXTRA:
            mid=(value+max(lower))//2
            cfg=dict(s["config"],points=[mid,value])
            trial=build(h,cfg,trial["signal"]["serial"])["plans"][0]
            if key=="start" and "probe_distance" in s:
                self.tune_start(h,trial)
            s["refined"]=True
            self.reason="未検出点と検出点の中間を詳細探索"
            s["plans"].insert(s["index"]+1,deepcopy(s["plans"][s["index"]]))
            self.extra+=1
        else:
            self.reason="検出点の再現性を確認"
        s["plans"].insert(s["index"]+1,trial)
        self.extra+=1
