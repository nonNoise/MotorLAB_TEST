"""Conservative closed-loop position fit and append-only individual records."""
import json
from copy import deepcopy
import numpy as np
from .models import asset_folder, convert, field, fingerprint, save_new


def fit_position(rows, result):
    t,u,y=np.asarray([(r[1],r[2],r[3]) for r in rows],dtype=float).T
    dt=float(np.median(np.diff(t)))*1e-9
    if dt<=0 or np.max(np.abs(np.diff(t)*1e-9/dt-1))>0.1:
        return "周期のばらつきが大きいため同定保留"
    u-=u[0]
    y-=y[0]
    changes=np.flatnonzero(np.diff(u))
    if len(changes)<80:
        return "指令変化が不足しているため同定保留"
    split=int(changes[len(changes)*2//3])
    end=int(changes[-1])+2
    if np.ptp(y[split:end])<5 or np.ptp(y[:split])<5:
        return "検証可能な応答が不足しているため同定保留"
    candidates=[]
    for lag in range(21):
        X=np.column_stack((y[20:split-1],u[20-lag:split-1-lag]))
        (a,b),_,rank,_=np.linalg.lstsq(X,y[21:split],rcond=None)
        if rank==2 and 0<a<1 and b>0:
            candidates.append((np.mean((X@[a,b]-y[21:split])**2),lag,float(a),float(b)))
    if not candidates:
        return "安定な一次モデルが得られず同定保留"
    _,lag,a,b=min(candidates)
    pred=y[split-1]
    errors=[]
    for i in range(split,end):
        pred=a*pred+b*u[i-1-lag]
        errors.append(y[i]-pred)
    mse=float(np.mean(np.square(errors)))
    score=1-mse/float(np.var(y[split:end]))
    result["validation"]=field(dict(r2=score,rmse=mse**0.5,method="last third of command changes, free simulation"),
                               "R² [1], RMSE [pulse]","calculated")
    if score<0.9 or lag==20:
        return "検証精度不足または探索端のため同定保留"
    for key,value,unit in [
        ("gain",b/(1-a),"pulse/pulse"),("time_constant",float(-dt/np.log(a)),"s"),
        ("delay",lag*dt,"s (extra input delay)"),
        ("discrete_model",dict(a=a,b=b,lag=lag,dt=dt,equation="y[k+1]=a*y[k]+b*u[k-lag]"),
         "a,b [1], lag [sample], dt [s]"),
        ("transfer_function",f"{b} z^-{lag+1} / (1 - {a} z^-1)","pulse/pulse")]:
        result[key]=field(value,unit,"identified")
    return "閉ループ位置応答の一次近似（同一試験内で検証）"


def archive(root,folder,template,ref,meta,rows,kind,series=None):
    model=deepcopy(template)
    if ref:
        base=asset_folder(root,ref)
        snapshot=json.loads((base/"scans"/(ref["scan"]+".json")).read_text(encoding="utf8"))
        model=snapshot["model"]
        if (model["key"]!=template["key"] or
                model["data_provenance"]["template_sha256"]!=fingerprint(template)):
            raise ValueError("スキャンと機種モデルが一致しません")
    if meta.get("hand_turn"):
        turn=meta["hand_turn"]
        model["resolution"]["measured_feedback_per_rev"]=turn["feedback_per_turn"]
        model["data_provenance"]["hand_turn_id"]=turn["id"]
    result=model["identified_model"]
    meta["identification_status"]="NOT_VALIDATED"
    if series or meta.get("session_motion"):
        signal=series["plans"][series["index"]]["signal"] if series else meta["signal"]
        for k,unit in (("lower","pulse"),("upper","pulse"),("accel","pulse/s²")):
            model["safety_limits"][k]=field(signal[k],unit,"manual")
    reason="中断のため同定対象外"
    if kind:
        rev=meta["profile"]["pulses_per_rev"]
        if model["resolution"]["command_per_rev"]["source"]!="scanned":
            model["resolution"]["command_per_rev"]=field(rev,"pulse/rev","manual")
        for key,k,unit in (("travel","max_travel_pulses","pulse"),("velocity","max_velocity_pps","pulse/s"),
                           ("following_error","max_following_pulses","pulse")):
            model["safety_limits"][key]=field(meta["profile"][k],unit,"manual")
            model["safety_limits"]["effective_"+key]=field(meta["effective_limits"][k],unit,"calculated")
    if kind==2 and "command_velocity_pps" in meta["effective_limits"]:
        model["safety_limits"]["feedback_peak"]=field(meta["profile"]["feedback_peak_pps"],"pulse/s","manual")
        model["safety_limits"]["command_velocity"]=field(meta["profile"]["max_velocity_pps"],"pulse/s","calculated")
    if meta["status"]=="MEASURED":
        positions=[r[3] for r in rows]
        speed=max(abs(r[4]) for r in rows)
        for k,v,unit in (("min_position",min(positions),"pulse"),("max_position",max(positions),"pulse"),
                         ("max_velocity",speed,"pulse/s")):
            model["tested_limits"][k]=field(v,unit,"measured")
        if kind:
            model["tested_limits"]["peak_rpm"]=field(convert(speed,rev,"velocity"),"rpm","calculated")
        reason="位置指令の変化がないため動特性は未同定"
        if meta.get("probe"):
            reason=meta["coarse"]["reason"]
        elif not series and kind==2 and len(rows)>100:
            try:
                reason=fit_position(rows,result)
            except np.linalg.LinAlgError:
                reason="数値計算が収束せず同定保留"
        if series:
            from .characterize import evaluate
            try:
                reason=evaluate(meta,rows,result,series)
            except np.linalg.LinAlgError:
                reason="数値解析保留"
    if series:
        meta["series"]=series
        model["data_provenance"]["identification_status"]=meta["identification_status"]
    model["data_provenance"].update(run_id=meta["run_id"],analysis=reason,started_at=meta["started_at"])
    save_new(folder/"identified_model.json",dict(reference=ref,run_id=meta["run_id"],reason=reason,identification_status=meta["identification_status"],identified_model=result))
    save_new(folder/"merged_model.json",model)
    meta["analysis"]=reason
    if ref:
        save_new(base/"runs"/(meta["run_id"]+".json"),dict(reference=ref,run_id=meta["run_id"],
                 status=meta["status"],analysis=reason,identified_model=result,
                 identification_status=meta["identification_status"],metrics=meta.get("metrics"),
                 files=[meta["run_id"]+"/"+n for n in ("samples.csv","result.json","merged_model.json","identified_model.json")]))
