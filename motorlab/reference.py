"""Offline console evidence. This module never creates commands or motion limits."""
import json
import math
from pathlib import Path
from .models import MODELS, field, model_ids


def acceleration(value, unit, pulses_per_rev):
    if value is None:
        return None
    if (type(pulses_per_rev) is not int or pulses_per_rev<=0 or
            type(value) not in (float,int) or not math.isfinite(value)):
        raise ValueError("invalid acceleration or resolution")
    rad_per_pulse=math.tau/pulses_per_rev
    if unit=="pulse/s²":
        pulse,rad=value,value*rad_per_pulse
    elif unit=="rad/s²":
        pulse,rad=value/rad_per_pulse,value
    else:
        raise ValueError("unknown acceleration unit")
    return dict(pulse_s2=pulse,rad_s2=rad,rpm_s=pulse*60/pulses_per_rev)


def summarize(record):
    c=record["conditions"]
    rev=c["pulses_per_revolution"]
    result={}
    for key,series in record["series"].items():
        unit=series["unit"]
        rows=series["rows"]
        passing=[r["actual"] for r in rows if r["result"]=="PASS"]
        limited=[r["actual"] for r in rows if r["result"] in ("RETRY","TRACKING_LIMIT")]
        result[key]=dict(unit=unit,max_pass=field(max(passing,default=None),unit,"measured"),
                         converted=acceleration(max(passing,default=None),unit,rev),
                         nonpass_peak=field(max(limited,default=None),unit,"measured"))
    nominal=record.get("nominal_model",{})
    return dict(evidence=record,measured=result,
                calculated=dict(characterization_speed_pulse_s=c["characterization_speed_rpm"]*rev/60,
                                position_resolution_deg=360/rev,encoder_resolution_deg=360/c["encoder_counts_per_revolution"],
                                nominal_simulation_only={k:acceleration(nominal.get(k+"_pulse_s2"),"pulse/s²",rev)
                                                         for k in ("acceleration","deceleration")}),
                for_motion=False)


def read_reference(path):
    record=json.loads(Path(path).read_text(encoding="utf8"))
    if record["schema"]!="motorlab.reference.v1":
        raise ValueError("invalid reference schema")
    return record


def for_report(model):
    ids=model_ids(model)
    for path in MODELS.glob("*.reference.json"):
        try:
            ref=read_reference(path)
            if all(int(ref[k],0)==ids[k] for k in ("vendor_id","product_code")):
                c=ref["conditions"]
                if (c["mode"]!=3 or c["load_condition"]!="no_load" or
                        c["characterization_speed_rpm"]!=1500 or ref["physical_limits_confirmed"] is not False):
                    continue
                data=summarize(ref)
                if not all(data["measured"][k]["converted"] for k in
                           ("acceleration","deceleration","angular_acceleration_trial_4")):
                    continue
                if any(type(n) not in (int,float) or not math.isfinite(n) for n in
                       (ref["observed_speed_rpm"],c["deceleration_tolerance_percent"])):
                    continue
                json.dumps(data,allow_nan=False)
                data.update(current_mode=model["communication"]["setup"]["mode"]["value"],
                            match="vendor_product_only",direct_comparison=False)
                return data
        except (OSError,ValueError,KeyError,TypeError,ZeroDivisionError,OverflowError,AttributeError):
            continue
    return None


def compare(base,trial):
    """Compare a second measured series at matching mode, speed and decel tolerance."""
    for k in ("vendor_id","product_code"):
        if int(base[k],0)!=int(trial[k],0):
            raise ValueError(k)
    for k in ("mode","loop_mode","control_period_us","characterization_speed_rpm"):
        if base["conditions"][k]!=trial["conditions"][k]:
            raise ValueError(k)
    a,b=summarize(base),summarize(trial)
    changes={}
    for key,s in a["measured"].items():
        left=s["converted"]
        right=b["measured"].get(key,{}).get("converted")
        if key=="deceleration" and base["conditions"].get("deceleration_tolerance_percent")!=trial["conditions"].get("deceleration_tolerance_percent"):
            right=None
        changes[key]=(100*(right["rad_s2"]/left["rad_s2"]-1)
                      if left and right and left["rad_s2"] else None)
    return dict(base=a,trial=b,max_pass_change_percent=changes)


if __name__=="__main__":
    import argparse
    cli=argparse.ArgumentParser()
    cli.add_argument("reference",type=Path)
    cli.add_argument("--trial",type=Path)
    args=cli.parse_args()
    record=read_reference(args.reference)
    report=compare(record,read_reference(args.trial)) if args.trial else summarize(record)
    print(json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False))
