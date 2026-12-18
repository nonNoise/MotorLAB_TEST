"""Batch outputs for other programs: motor_model.json (control design, SI
units) and plots.json (downsampled curves for the result graphs)."""
import math

import numpy as np

from . import sequence

SCHEMA = "motorlab.motor_model.v1"
MAX_PLOT_POINTS = 600


def _f(x):
    return None if x is None else float(x)


def _tf(m):
    """Continuous transfer function theta/theta_cmd, without the delay."""
    K = m["gain"]
    if m["order"] == 0:
        return [K], [1.]
    if m["order"] == 1:
        return [K], [m["time_constant_s"], 1.]
    wn, z = m["natural_frequency_rad_s"], m["damping_ratio"]
    return [K * wn * wn], [1., 2 * z * wn, wn * wn]


def _state_space(m):
    K = m["gain"]
    if m["order"] == 0:
        return dict(A=[], B=[], C=[], D=[[K]])
    if m["order"] == 1:
        T = m["time_constant_s"]
        return dict(A=[[-1 / T]], B=[[K / T]], C=[[1.]], D=[[0.]])
    wn, z = m["natural_frequency_rad_s"], m["damping_ratio"]
    return dict(A=[[0., 1.], [-wn * wn, -2 * z * wn]], B=[[0.], [K * wn * wn]], C=[[1., 0.]], D=[[0.]])


def _matrices(d):
    """Discrete A, B, C, D as 2-D lists (n x n, n x 1, 1 x n, 1 x 1)."""
    A = d["A"]
    B = [[float(b)] for b in np.ravel(d["B"])] if A else []
    C = [[float(x) for x in np.ravel(d["C"])]] if A else []
    return dict(A=A, B=B, C=C, D=[[float(np.ravel(d["D"])[0]) if np.size(d["D"]) else 0.]])


def motor_model(batch_id, created_at, ctx, summaries, identification, model_ref, load_model=None):
    """Identified actuator model for controller design (e.g. an inverted pendulum).

    The motor with its drive is a closed-loop position servo:
    theta(s) = G(s) e^(-tau s) theta_cmd(s), positions in rad."""
    rev, enc = ctx["rev"], ctx["enc"]
    rad = 2 * math.pi / rev           # rad per command pulse
    rpm_to_rad = 2 * math.pi / 60
    s = lambda k: summaries.get(k) or {}
    idn = s("ident")
    model = None
    if idn.get("ok"):
        num, den = _tf(idn)
        d = idn["discrete"]
        model = dict(
            order=idn["order"], gain=_f(idn["gain"]), delay_s=_f(idn["delay_s"]),
            natural_frequency_rad_s=_f(idn.get("natural_frequency_rad_s")),
            natural_frequency_hz=_f(idn.get("natural_frequency_hz")),
            damping_ratio=_f(idn.get("damping_ratio")), time_constant_s=_f(idn.get("time_constant_s")),
            uncertainty=idn.get("uncertainty"), fit_rms_pct=_f(idn.get("fit_rms_pct")),
            transfer_function=dict(num=num, den=den, delay_s=_f(idn["delay_s"]), text=idn.get("transfer_function"),
                                   note="G(s) = num(s)/den(s) · e^(-delay_s·s)、係数は s の降べき"),
            state_space=dict(_state_space(idn), delay_s=_f(idn["delay_s"]),
                             note="dx/dt = A x + B u(t - delay_s), y = C x + D u。u=θ_cmd [rad], y=θ [rad]"),
            discrete=dict(Ts=sequence.DT, method="ZOH", **_matrices(d),
                          delay_samples=d["delay_samples"],
                          note="x[k+1] = A x[k] + B u[k - delay_samples], y[k] = C x[k] (+ D u)"),
            training_r2=_f(idn.get("training_r2")))
    sw, ac, db, rp, st, fr, va = (s(k) for k in ("sweep", "accel", "deadband", "repeat", "step", "freq", "validate"))
    step = (st.get("sizes") or [{}])[0]
    pulse = lambda v: None if v is None else v * rad
    return dict(
        schema=SCHEMA, batch=batch_id, created_at=created_at, device=model_ref,
        description=("モーター＋ドライバを閉ループの位置サーボとして同定したモデルです。"
                     "入力は位置指令 θ_cmd [rad]、出力は実位置 θ [rad]（6064h）。トルク・電流は含みません。"),
        identification=identification, units=dict(position="rad", velocity="rad/s", acceleration="rad/s^2", time="s"),
        conversion=dict(command_pulses_per_rev=rev, encoder_counts_per_rev=enc, rad_per_command_pulse=rad,
                        rad_per_encoder_count=2 * math.pi / enc, cycle_s=sequence.DT),
        model=model,
        limits=dict(
            max_speed_rad_s=_f(sw.get("max_stable_rpm") and sw["max_stable_rpm"] * rpm_to_rad),
            min_stable_speed_rad_s=_f(sw.get("min_stable_rpm") and sw["min_stable_rpm"] * rpm_to_rad),
            max_acceleration_rad_s2=_f(ac.get("max_accel_pps2") and ac["max_accel_pps2"] * rad),
            acceleration_by_speed=[dict(speed_rad_s=x["speed_pps"] * rad, max_acceleration_rad_s2=_f(
                x["max_ok_pps2"] and x["max_ok_pps2"] * rad), first_fail=x.get("reason")) for x in ac.get("speeds", [])],
            command_resolution_rad=rad, encoder_resolution_rad=2 * math.pi / enc,
            first_motion_rad=_f(pulse(db.get("first_motion_pulse"))),
            lost_motion_rad=_f(pulse(db.get("lost_motion_pulse"))),
            repeatability_rad=_f(pulse(rp.get("repeatability_pulse"))),
            note="試験した速度・加速度の範囲での実測値。範囲外では未確認です。"),
        performance=dict(
            bandwidth_hz=_f(fr.get("bandwidth_hz")), resonance_hz=_f(fr.get("resonance_hz")),
            step=dict(amplitude_rad=_f(pulse(step.get("size"))), first_motion_s=_f(step.get("delay_s")),
                      rise_s=_f(step.get("rise_s")), overshoot_pct=_f(step.get("overshoot_pct")),
                      settling_s=_f(step.get("settling_s")))),
        frequency_response=[dict(frequency_hz=p["frequency_hz"], gain=p["gain"], phase_deg=p["phase_deg"], repeats=p.get("n", 1),
                                 gain_std_db=_f(p.get("gain_std_db")), phase_std_deg=_f(p.get("phase_std_deg")))
                            for p in fr.get("points") or []],
        validation=dict(min_r2=_f(va.get("min_r2")), threshold_r2=_f(va.get("threshold_r2")),
                        runs=[dict(kind=x["kind"], r2=_f(x["r2"])) for x in va.get("runs") or []]),
        load=_load(load_model, batch_id),
        notes=["位置指令→実位置の閉ループ応答です。電流・トルク制御のモデルではありません。",
               "むだ時間には EtherCAT 1 ms 周期とドライブの遅れが含まれます。制御周期が違う場合は連続系モデルを離散化し直してください。",
               "倒立振子などで速度・加速度指令として使う場合も、上限（limits）の範囲で使ってください。"])


def _load(lm, batch_id):
    """This batch's load stage and the three-stage results (details: load_model.json)."""
    if not lm:
        return None
    here = next((x for x in lm["stages"] if x["batch"] == batch_id), None)
    return dict(stage=here and here["load"], label=here and here["label"], file="load_model.json",
                claim=lm["claim"], inertia=lm["inertia"], stiffness_N_m_per_rad=lm["stiffness_N_m_per_rad"],
                load_dependence=lm["load_dependence"])


def _thin(t, *ys, n=MAX_PLOT_POINTS):
    if len(t) <= n:
        idx = np.arange(len(t))
    else:
        idx = np.unique(np.linspace(0, len(t) - 1, n).astype(int))
    return [np.round(np.asarray(t)[idx], 4).tolist()] + [np.round(np.asarray(y)[idx], 3).tolist() for y in ys]


def plots(ctx, summaries, records):
    """Curves for the result graphs. Positions are relative to the run start."""
    model = ctx.get("model")
    out = dict(rev=ctx["rev"])
    steps = []
    for x in records.get("step", []):
        rows = x.get("rows")
        if not rows:
            continue
        a = np.asarray(rows, float)
        pre = x["spec"]["pre"]
        a = a[max(0, pre - 20):pre + 300]
        t = (a[:, 1] - a[0, 1]) / 1e9
        u, y = a[:, 2] - a[0, 2], a[:, 3] - a[0, 3]
        amp = x["spec"]["amplitude"]
        sim = sequence.simulate(model, u) if model else None
        curve = _thin(t, u / amp, y / amp, *([sim / amp] if sim is not None else []))
        steps.append(dict(size=x["spec"]["tag"]["size"], dir=x["spec"]["tag"]["dir"], t=curve[0], cmd=curve[1],
                          pos=curve[2], model=curve[3] if sim is not None else None))
    out["step"] = steps
    fr = summaries.get("freq") or {}
    pts = fr.get("points") or []
    out["freq"] = dict(f=[p["frequency_hz"] for p in pts], gain_db=[p["gain_db"] for p in pts],
                       phase=[p["phase_deg"] for p in pts], bandwidth_hz=fr.get("bandwidth_hz"),
                       gain_std_db=[p.get("gain_std_db") for p in pts], phase_std_deg=[p.get("phase_std_deg") for p in pts],
                       repeats=fr.get("repeats"))
    if model and pts:
        f = np.geomspace(min(pts[0]["frequency_hz"], .5), max(pts[-1]["frequency_hz"], 100), 120)
        num, den = _tf(model)
        s = 2j * np.pi * f
        H = np.polyval(num, s) / np.polyval(den, s) * np.exp(-s * model["delay_s"])
        out["freq"]["model"] = dict(f=f.round(4).tolist(), gain_db=np.round(20 * np.log10(np.abs(H)), 3).tolist(),
                                    phase=np.round(np.degrees(np.unwrap(np.angle(H))), 2).tolist())
    sw = summaries.get("sweep") or {}
    out["sweep"] = [dict(rpm=p["rpm"], measured_rpm=[(p.get(k) or {}).get("measured_rpm") for k in ("plus", "minus")],
                         ripple_pct=p.get("ripple_pct"), stable=p.get("stable")) for p in sw.get("points") or []]
    ac = summaries.get("accel") or {}
    out["accel"] = [dict(rpm=x["rpm"], max_ok_rev_s2=x["max_ok_rev_s2"],
                         first_fail_rev_s2=x["first_fail_pps2"] and x["first_fail_pps2"] / ctx["rev"])
                    for x in ac.get("speeds", [])]
    db = summaries.get("deadband") or {}
    out["deadband"] = db.get("sizes") or []
    val = []
    for x in records.get("validate", []):
        rows = x.get("rows")
        if not rows or not model:
            continue
        a = np.asarray(rows, float)
        t = (a[:, 1] - a[0, 1]) / 1e9
        u, y = a[:, 2] - a[0, 2], a[:, 3] - a[0, 3]
        curve = _thin(t, u, y, sequence.simulate(model, u), n=1500)
        val.append(dict(kind=x["spec"]["tag"]["kind"], r2=x["metrics"].get("r2"), t=curve[0], cmd=curve[1],
                        pos=curve[2], model=curve[3]))
    out["validate"] = val
    return out
