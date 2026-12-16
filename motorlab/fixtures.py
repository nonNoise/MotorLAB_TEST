"""Fixture records describe hardware, never its present installation state."""
import json
import math
from .runner import Conflict


def registry(root):
    path=root/"fixtures.json"
    items={}
    if not path.exists():
        return items
    try:
        data=json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data,list):
            raise ValueError
        for f in data:
            if not isinstance(f,dict) or not all(isinstance(f.get(k),str) and f[k].strip()
                    for k in ("id","name","arm","hub","mounting","model_key")) or f["id"] in items:
                raise ValueError
            for k in ("mass_g","radius_mm","max_load_g","max_velocity_pps",
                      "max_acceleration_pps2","min_position_pulses","max_position_pulses",
                      "max_following_pulses","max_travel_pulses","pulses_per_rev"):
                x=f.get(k)
                if type(x) not in (int,float) or not math.isfinite(x):
                    raise ValueError
                if k not in ("min_position_pulses","max_position_pulses") and x<=0:
                    raise ValueError
            if f["mass_g"]>f["max_load_g"] or f["min_position_pulses"]>=f["max_position_pulses"]:
                raise ValueError
            if "speed_sweep" in f:
                sweep=f["speed_sweep"]
                if not isinstance(sweep,dict):
                    raise ValueError
                for k in ("max_travel_pulses","max_acceleration_pps2","max_velocity_pps"):
                    if type(sweep.get(k))!=int or not 0<sweep[k]<=min(f[k],2147483647):
                        raise ValueError
            items[f["id"]]=f
    except (OSError,TypeError,ValueError,OverflowError) as exc:
        raise Conflict("治具登録 results/fixtures.json を確認してください。") from exc
    return items


def check_limits(f,p,key):
    if (f["model_key"]!=key or f["pulses_per_rev"]!=p["pulses_per_rev"] or
            f["min_position_pulses"]>p["center"]-p["budget"] or
            f["max_position_pulses"]<p["center"]+p["budget"] or
            any(f[k]<p[k] for k in ("max_velocity_pps","max_acceleration_pps2",
                                     "max_following_pulses","max_travel_pulses"))):
        checks=[("model_key","=",key),("pulses_per_rev","=",p["pulses_per_rev"]),
                ("min_position_pulses","≤",p["center"]-p["budget"]),
                ("max_position_pulses","≥",p["center"]+p["budget"])]
        checks.extend((k,"≥",p[k]) for k in ("max_velocity_pps","max_acceleration_pps2",
                                               "max_following_pulses","max_travel_pulses"))
        for k,op,v in checks:
            if (op=="=" and f[k]!=v) or (op=="≤" and f[k]>v) or (op=="≥" and f[k]<v):
                raise Conflict(f"治具の対応機種・許容範囲外です。fixture.{k}={f[k]} ／ 条件 {op} {v}")


def confirm(plan,payload):
    """No operator checkboxes: the person running AUTO knows the rig.
    Pressing start is the only confirmation."""
    return None
