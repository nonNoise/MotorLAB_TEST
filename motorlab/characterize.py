"""One independently confirmed point at a time. All distances are shaft pulses."""
import math
import numpy as np
from .runner import Conflict
from .models import field

# id, caption, waveform, point variable
RECIPES = [
    ("enable","励磁時の位置変動","Hold",None),
    ("step","最小動作ステップ探索","Step","amplitude"),
    ("start","最小起動速度探索","Ramp","rate"),
    ("stable","最小安定回転速度探索","Ramp","rate"),
    ("latency","起動遅延","Step",None),
    ("slow","低速連続回転","Ramp",None),
    ("speed","速度掃引","Ramp","rate"),
    ("accel","加減速度掃引","Ramp","rise"),
    ("reverse","正逆転応答","Triangle",None),
    ("repeat","位置決め再現性","Triangle",None),
    ("stop","停止応答","Ramp",None),
    ("sine","正弦波追従","Sine",None),
    ("chirp","チャープ追従","Chirp",None),
    ("frequency","周波数応答","Sine","f0_mhz"),
    ("identify","位置応答モデル同定・別試験で検証","Chirp",None),
]
SHAPES=("Hold","Step","Ramp","Sine","Chirp","Triangle")
LABELS=dict(pre="励磁後の静止記録 ms",duration="信号時間 ms",post="終端保持 ms",
            rise="立上り・立下り ms",amplitude="振幅 pulse",rate="定速部 pulse/s",
            f0_mhz="周波数 / 開始 mHz",f1_mhz="終了 mHz",cycles="往復回数",
            window="判定窓 ms",tolerance="安定速度の許容差 %",score="検証の最低 R² %")


def choices(model):
    supported=model["capabilities"].get("signals",[])
    result=[]
    for key,name,shape,sweep in RECIPES:
        fields=["pre","duration","post","window"]
        if shape!="Hold":
            fields+=["rise","rate" if shape=="Ramp" else "amplitude"]
        if shape in ("Sine","Chirp"):
            fields.append("f0_mhz")
        if shape=="Chirp":
            fields.append("f1_mhz")
        if shape=="Triangle":
            fields.append("cycles")
        if shape=="Ramp":
            fields.append("tolerance")
        if key=="identify":
            fields.append("score")
        result.append(dict(key=key,name=name,shape=shape,sweep=sweep,
                           fields={k:LABELS[k] for k in fields},supported=shape in supported))
    return result


def require_scan(hw):
    scan=hw.scanned
    rev=scan.get("resolution",{}).get("command_per_rev",{}).get("value")
    encoder=scan.get("resolution",{}).get("encoder_per_rev",{}).get("value")
    mode=scan.get("drive_parameters",{}).get("loop_mode",{}).get("value")
    mask=scan.get("mode_mask")
    if mask is None or not mask & (1<<(hw.model["communication"]["setup"]["mode"]["value"]-1)):
        raise Conflict("今回の6502読取でCSP対応を確認できません。")
    if not hw.ref or not rev or not encoder or encoder<1 or mode!=2 or not hw.rest_reference:
        raise Conflict("今回の閉ループ・指令分解能・エンコーダ読取と工程01が必要です。")
    if "relative_move" not in hw.supported or hw.session_hold or rev!=hw.profile.get("pulses_per_rev"):
        raise Conflict("移動対応と実機に一致する移動用設定が必要です。")
    p=hw.profile
    if p.get("allow_characterization") is not True or p.get("allow_enable") is not True:
        raise Conflict("移動用設定で拡張試験の許可が必要です。")
    values=[p.get(k) for k in ("min_position_pulses","max_position_pulses","max_acceleration_pps2")]
    if any(type(x)!=int or abs(x)>2147483647 for x in values) or values[0]>=values[1] or values[2]<=0:
        raise Conflict("絶対位置の上下限・指令加速度上限を確認してください。")
    return rev,encoder,values


def build(hw,config,serial):
    if not isinstance(config,dict):
        raise Conflict("試験条件を確認してください。")
    c=next((c for c in choices(hw.model) if c["key"]==config.get("key") and c["supported"]),None)
    if not c or config.get("approved") is not True:
        raise Conflict("対応試験を選び、条件を承認してください。")
    return validate_plan(hw,c,config,serial)


def validate_plan(hw,c,config,serial):
    rev,encoder,(lower,upper,accel)=require_scan(hw)
    if type(serial)!=int or not 0<=serial<=0xffffffff:
        raise Conflict("個体シリアルの読取が必要です。")
    config={k:config[k] for k in (*c["fields"],"points","key","approved") if k in config}
    points=config.get("points",[])
    sweep=c["sweep"]
    if not isinstance(points,list) or len(points)>100 or (sweep and len(points)<2) or (not sweep and points):
        raise Conflict("探索・掃引には2～100点を指定してください。")
    if any(type(n)!=int or not 0<n<=2147483647 for n in points) or points!=sorted(set(points)):
        raise Conflict("探索点は正の整数で昇順に指定してください。")
    dt=hw.model["communication"]["setup"]["cycle_ns"]["value"]*1e-9
    if not math.isclose(dt,.001):
        raise Conflict("未対応の周期です。")
    plans=[]
    for point in points or [None]:
        v={k:config.get(k) for k in c["fields"]}
        if sweep:
            v[sweep]=point
        if any(type(n)!=int or not 0<n<=2147483647 for n in v.values()):
            raise Conflict("全条件に正の整数が必要です。")
        d,r,w=v["duration"],v.get("rise",1),v["window"]
        count=v["pre"]+d+v["post"]
        shape=c["shape"]
        if count>60000 or min(v["pre"],v["post"])<w or w<2 or d<max(2*r,2*w):
            raise Conflict("全体60秒以内、静止・終端は判定窓以上、信号時間は立上りと判定窓の各2倍以上が必要です。")
        a,rate=v.get("amplitude",0),v.get("rate",0)
        f=v.get("f0_mhz",0)
        g=v.get("f1_mhz",f)
        cycles=v.get("cycles",1)
        if shape=="Ramp" and (d-2*r<3*w or v["tolerance"]>=100):
            raise Conflict("定速部は判定窓3個以上、速度許容差は100%未満が必要です。")
        if shape=="Triangle" and (cycles<2 or d%(2*cycles) or d<4*cycles*r):
            raise Conflict("往復2回以上、半周期は整数msかつ立上りの2倍以上が必要です。")
        if f and (max(f,g)>=500000 or (d-2*r)*f<2_000_000 or (shape=="Chirp" and f>=g)):
            raise Conflict("平坦部に開始周波数2周期以上、500 Hz未満、チャープは昇順が必要です。")
        if v.get("score",1)>100:
            raise Conflict("検証精度は100%以内です。")
        t=r*dt
        distance=a
        vel=acc=0
        if shape=="Step":
            vel,acc=1.5*a/t,6*a/t**2
        if shape=="Ramp":
            distance,vel,acc=rate*(d-r)*dt,rate,rate/t
        if shape=="Triangle":
            vel=a/(d*dt/(2*cycles)-t)
            acc=vel/t
        if f:
            omega=2*math.pi*max(f,g)/1000
            vel=a*(omega+math.pi/(2*t))
            acc=a*(omega**2+math.pi*omega/t+math.pi**2/(2*t**2)+2*math.pi*abs(g-f)/d)
        p=hw.profile
        # Limiter removed: travel, velocity and acceleration are not bounded.
        if shape!="Hold" and distance<.5:
            raise Conflict("指令が量子化で消失します。条件を見直してください。")
        signal=dict(shape=SHAPES.index(shape),pre=v["pre"],duration=d,post=v["post"],rise=r,
                    amplitude=a,rate=rate,f0_mhz=f,f1_mhz=g,cycles=cycles,
                    lower=lower,upper=upper,accel=accel,serial=serial,resolution=rev)
        plans.append(dict(signal=signal,point=point,peak_velocity_bound=vel,peak_acceleration_bound=acc))
    if c["key"]=="identify":
        train=plans[0]
        sig=train["signal"]
        plans.append(dict(train,signal=dict(sig,f0_mhz=sig["f1_mhz"],f1_mhz=sig["f0_mhz"])))
    return dict(recipe=c["key"],shape=c["shape"],plans=plans,index=0,results=[],config=config,
                encoder=encoder,noise=hw.rest_reference["span"],dt=dt)


def sustained(mask,w):
    idx=np.flatnonzero(np.diff(np.r_[False,mask,False]))
    hits=idx[::2][np.diff(idx.reshape(-1,2),axis=1).ravel()>=w]
    return int(hits[0]) if len(hits) else None


def analyze(series,rows):
    plan=series["plans"][series["index"]]
    s=plan["signal"]
    cfg=series["config"]
    w=cfg["window"]
    a=np.asarray(rows,dtype=float)
    t=a[:,1]*1e-9
    u=a[:,2]-a[0,2]
    y=a[:,3]-a[0,3]
    begin=s["pre"]
    end=begin+s["duration"]
    rest=y[begin-w:begin]
    baseline=float(np.median(rest))
    scale=s["resolution"]/series["encoder"]
    threshold=max(math.ceil(scale),1+series["noise"],1+int(np.ptp(rest)))
    displacement=y-baseline
    hit=sustained(displacement[begin:end]>=threshold,w)
    cmd=np.flatnonzero(u>0)
    first=int(cmd[0]) if len(cmd) else None
    timing=bool(np.all(np.abs(np.diff(t)-series["dt"])<=.1*series["dt"]))
    moved=None
    delay=None
    quiet_start=np.ptp(rest)<max(math.ceil(scale),1+series["noise"])
    if first is not None and timing and quiet_start and np.max(u)>=threshold:
        if hit is not None and begin+hit>=first:
            moved=True
            delay=float(t[begin+hit]-t[first])
        elif hit is None and np.count_nonzero(u[begin:end]>=threshold)>=w:
            moved=False
    result=dict(point=plan["point"],threshold_pulse=threshold,enable_peak_pulse=float(np.max(np.abs(y[:begin]))),
                timing_valid=timing,rotation_detected=moved,start_delay_s=delay,
                peak_error_pulse=float(np.max(np.abs(u-y))),tracking_rmse_pulse=float(np.sqrt(np.mean((u-y)**2))))
    if series["shape"]=="Ramp":
        left,right=begin+s["rise"],end-s["rise"]
        window=plan.get("speed_window",w)
        pos=np.arange(left,right+1,window)
        speeds=np.diff(y[pos])/np.diff(t[pos])
        # Feedback changes over a PDO cycle can exceed one encoder count.
        # Preserve the measured increment separately from nominal resolution.
        if timing and right>left:
            result.update(max_position_change_pulse=int(np.max(np.abs(np.diff(y[left:right+1])))),
                          plateau_s=float(t[right]-t[left]),
                          plateau_delta_pulse=int(y[right]-y[left]),
                          window_pps=speeds.tolist())
        tol=s["rate"]*cfg["tolerance"]/100
        stable=None
        if timing and len(speeds)>=3 and tol*window*series["dt"]>=scale and s["rate"]*window*series["dt"]>=threshold:
            stable=bool(moved and np.all(np.abs(speeds-s["rate"])<=tol)) if moved is not None else None
        # Velocity step with the programmed acceleration-limited edge.
        velocity=a[begin:right,4]
        rise_time=overshoot=None
        if timing and moved and np.ptp(velocity)>0:
            lo=sustained(velocity>=.1*s["rate"],w)
            hi=sustained(velocity>=.9*s["rate"],w)
            if lo is not None and hi is not None and hi>lo:
                rise_time=float(t[begin+hi]-t[begin+lo])
                overshoot=float(max(0,np.max(velocity)-s["rate"]))
        result.update(velocity_rise_10_90_s=rise_time,velocity_overshoot_pps=overshoot)
        # Fit the reported velocity during each programmed slope, not its setpoint.
        for name,start in (("measured_accel_pps2",begin),("measured_decel_pps2",right)):
            part=slice(start,start+s["rise"]+1)
            x=t[part]-t[start]
            v=a[part,4]
            result[name]=(float(np.polyfit(x,v,1)[0]) if timing and moved and
                          len(v)>=w and np.ptp(v)>0 else None)
        result.update(stable=stable,mean_pps=float(np.mean(speeds)),speed_std_pps=float(np.std(speeds)),
                      command_accel_pps2=s["rate"]/(s["rise"]*series["dt"]))
        quiet=(np.abs(y-y[-1])<threshold)&(a[:,4]==0)
        last=np.flatnonzero(~quiet[end:])
        k=int(last[-1]+1) if len(last) else 0
        result["settling_after_stop_s"]=float(t[end+k]-t[end]) if timing and moved and len(y)-end-k>=w else None
        result["stop_travel_pulse"]=float(np.max(np.abs(y[end:]-y[end]))) if moved else None
    if series["shape"]=="Triangle":
        half=s["duration"]//(2*s["cycles"])
        peaks=y[begin+half:end:2*half]
        returns=y[begin+2*half:end+1:2*half]
        reached=bool(moved and np.all(peaks-returns>=threshold))
        result.update(return_span_pulse=float(np.ptp(returns)) if reached else None,
                      peak_span_pulse=float(np.ptp(peaks)) if reached else None,
                      reverse_delays_s=[])
        for i in range(begin+half,end,half):
            direction=-1 if u[i]>0 else 1
            k=sustained(direction*(y[i:i+half]-y[i])>=threshold,w)
            result["reverse_delays_s"].append(float(t[i+k]-t[i]) if timing and k is not None else None)
    if series["shape"]=="Sine":
        sl=slice(begin+s["rise"],end-s["rise"])
        omega=2*np.pi*s["f0_mhz"]/1000
        X=np.column_stack([np.sin(omega*t[sl]),np.cos(omega*t[sl]),np.ones(len(t[sl]))])
        z=np.linalg.lstsq(X,np.column_stack([u[sl],y[sl]]),rcond=None)[0]
        U,Y=z[0]+1j*z[1]
        H=Y/U if timing and min(abs(U),abs(Y))>=threshold else None
        result.update(frequency_hz=s["f0_mhz"]/1000,gain=float(abs(H)) if H is not None else None,
                      phase_deg=float(np.angle(H,deg=True)) if H is not None else None)
    return result


def evaluate(meta, rows, result, series):
    if series.get("custom"):
        # AUTO 03-13: analysed by motorlab.sequence at batch level.
        return "計測完了（AUTOで解析）"
    metrics=analyze(series,rows)
    metrics["run_id"]=meta["run_id"]
    series["results"].append(metrics)
    meta["metrics"]=metrics
    key=series["recipe"]
    if key in ("step","start","stable"):
        flag="stable" if key=="stable" else "rotation_detected"
        valid=min((r for r in series["results"] if r[flag] is True),key=lambda r:r["point"],default=None)
        metrics["minimum_confirmed"]=valid["point"] if valid else None
        metrics["minimum_unit"]="pulse" if key=="step" else "pulse/s"
        metrics["lower_points_resolved"]=bool(valid and not any(p["point"]<valid["point"] for p in series["plans"][series["index"]+1:]) and all(r[flag] is False for r in series["results"]
                                                          if r["point"]<valid["point"]))
    if key!="identify":
        return "計測完了・性能モデル未検証"
    from .identification import fit_position
    from .response_models import second_order, validate, describe
    if not metrics["timing_valid"] or metrics["rotation_detected"] is not True or np.ptp([row[3] for row in rows])<metrics["threshold_pulse"]:
        return "回転または周期を確認できず同定保留"
    if series["index"]==0:
        reason=fit_position(rows,result)
        series["second_order"]=second_order(rows,series["dt"])
        if result["discrete_model"]["value"] is None and not series["second_order"]:
            return reason
        series["candidate"]=dict(result)
        return "位置応答の候補を保存。別走行の下降チャープで検証します。"
    candidate=series.get("candidate")
    if not candidate or series["results"][0]["run_id"]==meta["run_id"]:
        return "独立した学習データなし"
    m=candidate["discrete_model"]["value"]
    u,y=np.asarray([(row[2],row[3]) for row in rows],float).T
    u-=u[0]
    y-=y[0]
    if np.var(y)==0 or np.ptp(y)<metrics["threshold_pulse"]:
        return "検証応答不足"
    models={"first_order":m,"second_order":series.get("second_order")}
    scores,winner=validate(models,u,y,series["config"]["score"]/100)
    if not scores:
        return "検証応答不足"
    if winner:
        result.update(candidate)
        describe(result,models[winner])
    best=scores[winner or max(scores,key=lambda k:scores[k]["r2"])]
    result["validation"]=field(dict(training=series["results"][0]["run_id"],validation=meta["run_id"],
                                    selected=winner,comparison=scores,**best),
                               "R² [1], RMSE [pulse]","calculated")
    metrics["validation_r2"]=best["r2"]
    meta["identification_status"]="VALIDATED" if winner else "REJECTED"
    if not winner:
        return "独立検証不合格・モデル未確定"
    return ("閉ループ二次モデル" if winner=="second_order" else "閉ループ一次モデル")+"・独立検証合格"


def suggested_conditions(hw):
    """Draft only. Derive times and amplitudes from the last confirmed 03 trajectory."""
    p=hw.profile
    ref=hw.move_signal()
    a=abs(ref["amplitude"])
    span=ref["rise"]
    step=hw.motion_candidate()["values"]["move_pulses"]
    out={}
    for recipe in choices(hw.model):
        key,shape=recipe["key"],recipe["shape"]
        if not recipe["supported"]:
            continue
        values=dict(pre=ref["pre"],duration=ref["duration"],post=ref["post"],rise=span,
                    window=span//10,amplitude=a)
        if shape=="Ramp":
            rate=min(a,p["max_velocity_pps"],p["max_acceleration_pps2"],
                     (p["max_travel_pulses"]-1)//3)
            values.update(rate=rate,duration=4*span)
            if recipe["sweep"]=="rate":
                values["points"]=sorted({max(1,rate//2),rate})
            if recipe["sweep"]=="rise":
                values["points"]=[span//2,span]
        if shape=="Triangle":
            values.update(cycles=2,duration=8*span)
        if key=="step":
            values["points"]=sorted({max(1,step//2),step,a})
        if shape in ("Sine","Chirp"):
            # Stretch time until both the taper and the oscillation fit the approved bounds.
            for scale in range(1,10):
                f=1000//scale
                values.update(rise=span*scale,duration=6*span*scale,f0_mhz=f//2,f1_mhz=f)
                if key=="frequency":
                    values["points"]=[f//2,f]
                if key=="sine":
                    values["f0_mhz"]=f
                if (values["duration"]-2*values["rise"])*values["f0_mhz"]<2_000_000:
                    values["duration"]+=span
                try:
                    validate_plan(hw,recipe,values,ref["serial"])
                    break
                except Conflict:
                    continue
        # Tolerance and validation score belong to the operator. Never propose acceptance criteria.
        check=dict(values,tolerance=1,score=100)
        try:
            validate_plan(hw,recipe,check,ref["serial"])
        except Conflict:
            continue
        out[key]={k:values[k] for k in recipe["fields"] if k in values}
        if recipe["sweep"]:
            out[key][recipe["sweep"]]=",".join(map(str,values["points"]))
    return out
