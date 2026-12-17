"""Load stages for AUTO, in the demo's order: no load, symmetric weights,
one weight on one side. Each stage is a full 01-13 batch; the comparison
reads the latest saved batch of each stage for the same drive."""
import json
import math
import re

from .runner import Conflict

ORDER = ("none", "symmetric", "single")
LABELS = {"none": "無負荷", "symmetric": "左右対称おもり", "single": "片側おもり"}
NEXT = {"none": "symmetric", "symmetric": "single"}
G = 9.80665
# (key in the system model, label, unit, scale, digits)
METRICS = [("bandwidth", "位置制御帯域", "Hz", 1, 3), ("natural_frequency", "固有周波数", "Hz", 1, 3),
           ("damping_ratio", "減衰比", "", 1, 3), ("delay", "むだ時間", "ms", 1000, 3),
           ("step_rise", "立上り時間", "ms", 1000, 3), ("step_overshoot", "オーバーシュート", "%", 1, 3),
           ("max_acceleration", "最大加速度", "rev/s²", 1, 4), ("max_stable_speed", "最高安定速度", "rpm", 1, 4),
           ("repeatability", "再現性", "pulse", 1, 3), ("reversal", "反転差", "pulse", 1, 3),
           ("lost_motion", "ロストモーション", "pulse", 1, 3), ("first_motion", "最小動作量", "pulse", 1, 3),
           ("validation", "検証 R²", "", 1, 4)]


def select(value):
    """The load chosen at start. Mass and radius come from the operator."""
    if not value:
        return dict(kind="none")
    if not isinstance(value, dict) or value.get("kind") not in LABELS:
        raise Conflict("負荷（無負荷・左右対称おもり・片側おもり）を確認してください。")
    if value["kind"] == "none":
        return dict(kind="none")
    try:
        mass, radius = float(value.get("mass_g")), float(value.get("radius_mm"))
    except (TypeError, ValueError):
        mass = radius = float("nan")
    if not (math.isfinite(mass) and math.isfinite(radius) and 0 < mass <= 1e6 and 0 < radius <= 1e5):
        raise Conflict("おもりの質量（g）と取付半径（mm）を入力してください。")
    return dict(kind=value["kind"], mass_g=mass, radius_mm=radius)


def label(load):
    load = load or dict(kind="none")
    if load["kind"] == "none":
        return LABELS["none"]
    each = "各 " if load["kind"] == "symmetric" else ""
    return f'{LABELS[load["kind"]]}（{each}{load["mass_g"]:g} g ／ 半径 {load["radius_mm"]:g} mm）'


def added_inertia(load):
    """Point masses: kg·m². Symmetric is one weight on each side."""
    if not load or load["kind"] == "none":
        return 0.
    j = load["mass_g"] / 1000 * (load["radius_mm"] / 1000) ** 2
    return 2 * j if load["kind"] == "symmetric" else j


def gravity_torque(load):
    """Largest torque from the one-sided weight (arm horizontal), N·m."""
    if not load or load["kind"] != "single":
        return 0.
    return load["mass_g"] / 1000 * G * load["radius_mm"] / 1000


def _value(summary, key):
    for x in summary.get("system_model") or []:
        if x.get("key") == key and isinstance(x.get("value"), (int, float)):
            return float(x["value"])
    return None


def _response(summary):
    pts = ((summary.get("summaries") or {}).get("freq") or {}).get("points") or []
    return [(p["frequency_hz"], p["gain"] * complex(math.cos(math.radians(p["phase_deg"])), math.sin(math.radians(p["phase_deg"]))))
            for p in pts if p.get("gain")]


def base_inertia(base, loaded, dj):
    """J of the unloaded axis from the two 10 frequency responses.

    For a position loop around an inertia, H = N(s)/(J s² + D(s)) whatever
    the controller (N, D: its gains; the EtherCAT command delay removed).
    Adding dJ changes only the s² term, so 1/H1 − 1/H0 = dJ s²/N gives N at
    each frequency, and N/H0 = J s² + D(s) with D = d1 s + d0 (+ d_1/s for
    an integral term) is fitted by least squares for J."""
    tau = _value(base, "delay") or 0.
    undo = lambda f, h: h * complex(math.cos(2 * math.pi * f * tau), math.sin(2 * math.pi * f * tau))
    rows, rhs, used = [], [], 0
    other = _response(loaded)
    for f, h0 in _response(base):
        match = [h for g, h in other if abs(g - f) <= .02 * f]
        if not match or abs(h0) < .03 or abs(match[0]) < .03:
            continue
        h0, h1 = undo(f, h0), undo(f, match[0])
        diff = 1 / h1 - 1 / h0
        if abs(diff) < .02 * abs(1 / h0):  # no visible change at this frequency
            continue
        s_ = 2j * math.pi * f
        y = dj * s_ * s_ / diff / h0          # = J s² + D(s)
        w = min(abs(diff) / abs(1 / h0), 1.) / abs(y)
        cols = [s_ * s_, s_, 1, 1 / s_]
        rows += [[(c * w).real for c in cols], [(c * w).imag for c in cols]]
        rhs += [(y * w).real, (y * w).imag]
        used += 1
    if used < 2:
        return None, used
    import numpy as np
    A, b = np.array(rows, float), np.array(rhs, float)
    if used < 4:
        A = A[:, :3]  # too few points for an integral term
    sol = np.linalg.lstsq(A, b, rcond=None)[0]
    return float(sol[0]), used


def _same_drive(a, b):
    ra, rb = a.get("model_ref") or {}, b.get("model_ref") or {}
    if bool(a.get("simulated")) != bool(b.get("simulated")):
        return False  # demo results never mix with measurements
    return (ra.get("key"), json.dumps(ra.get("asset"), sort_keys=True)) == (rb.get("key"), json.dumps(rb.get("asset"), sort_keys=True))


def _stages(root, current):
    """Latest saved batch of each load stage for this drive; the current one wins."""
    stages = {}
    for path in sorted(root.glob("AUTO-*/summary.json"), key=lambda p: p.stat().st_mtime):
        if not re.fullmatch(r"AUTO-[0-9a-f]{32}", path.parent.name) or path.parent.name == current.get("id"):
            continue
        try:
            s = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if s.get("active") or not _same_drive(s, current):
            continue
        stages[(s.get("load") or {}).get("kind", "none")] = s
    stages[(current.get("load") or {}).get("kind", "none")] = current
    return stages


def _estimates(stages):
    """Inertia, stiffness and gravity sag from each weighted stage (SI units)."""
    out = []
    base = stages.get("none")
    for kind in ("symmetric", "single"):
        s = stages.get(kind)
        dj = added_inertia(s and s.get("load"))
        if not s or not base or not dj:
            continue
        j0, used = base_inertia(base, s, dj)
        e = dict(kind=kind, batch=s.get("id"), added_inertia_kg_m2=dj, points_used=used,
                 inertia_kg_m2=j0 if j0 and j0 > 0 else None)
        if e["inertia_kg_m2"] is None:
            e["why"] = ("10 周波数応答で負荷による変化が見える点が足りません。おもりを重く・半径を大きくするか、細かさを上げてください"
                        if used < 2 else "推定値が正になりませんでした（応答のばらつき）")
        wn0 = _value(base, "natural_frequency")
        if e["inertia_kg_m2"] and wn0:
            e["stiffness_N_m_per_rad"] = j0 * (2 * math.pi * wn0) ** 2
            if kind == "single":
                e["gravity_torque_max_N_m"] = gravity_torque(s.get("load"))
                e["gravity_sag_rad"] = e["gravity_torque_max_N_m"] / e["stiffness_N_m_per_rad"]
        out.append(e)
    return out


def compare(root, current):
    """Latest batch of each load stage for this drive, with derived values."""
    stages = _stages(root, current)
    cols = [dict(kind=k, label=label(stages[k].get("load")), id=stages[k].get("id"),
                 completed=stages[k].get("completed")) for k in ORDER if k in stages]
    rows = []
    for key, name, unit, scale, digits in METRICS:
        vals = [_value(stages[c["kind"]], key) for c in cols]
        if any(v is not None for v in vals):
            rows.append(dict(key=key, name=name, unit=unit,
                             values=[None if v is None else float(f"{v * scale:.{digits}g}") for v in vals]))
    derived = []
    for e in _estimates(stages):
        name = LABELS[e["kind"]]
        if e["inertia_kg_m2"] is None:
            derived.append(dict(name=f"慣性モーメント（{name}から）", value=None, unit="kg·m²", note=e["why"]))
            continue
        derived.append(dict(name=f"慣性モーメント（{name}から）", value=float(f'{e["inertia_kg_m2"]:.4g}'), unit="kg·m²",
                            note=f'推定：H=N/(Js²+D) で、おもりの追加慣性 {e["added_inertia_kg_m2"]:.3g} kg·m² による変化から算出（10の {e["points_used"]} 点）'))
        if "stiffness_N_m_per_rad" in e:
            derived.append(dict(name=f"位置ループ剛性（{name}から）", value=float(f'{e["stiffness_N_m_per_rad"]:.4g}'),
                                unit="N·m/rad", note="推定：K = J·ωn²（無負荷の固有周波数）"))
        if "gravity_torque_max_N_m" in e:
            derived.append(dict(name="片側おもりの重力トルク（最大）", value=float(f'{e["gravity_torque_max_N_m"]:.4g}'),
                                unit="N·m", note="m·g·r（アーム水平時）"))
            rev = stages[e["kind"]].get("pulses_per_rev") or 0
            if rev:
                derived.append(dict(name="重力による位置ずれ（推定）", value=float(f'{e["gravity_sag_rad"] * rev / (2 * math.pi):.3g}'),
                                    unit="pulse", note="重力トルク ÷ 剛性。実測は02・05の値と比べてください"))
    kind = (current.get("load") or {}).get("kind", "none")
    nxt = NEXT.get(kind)
    return dict(columns=cols, rows=rows, derived=derived,
                next=dict(kind=nxt, label=LABELS[nxt]) if nxt else None,
                missing=[LABELS[k] for k in ORDER if k not in stages])


def _num(x):
    return None if x is None else float(x)


def _stage_json(s):
    from .export import _tf
    load = s.get("load") or dict(kind="none")
    sm = s.get("summaries") or {}
    idn, va, fr, st = (sm.get(k) or {} for k in ("ident", "validate", "freq", "step"))
    model = None
    if idn.get("ok"):
        num, den = _tf(idn)
        model = dict(order=idn.get("order"), gain=_num(idn.get("gain")), delay_s=_num(idn.get("delay_s")),
                     natural_frequency_hz=_num(idn.get("natural_frequency_hz")),
                     damping_ratio=_num(idn.get("damping_ratio")), time_constant_s=_num(idn.get("time_constant_s")),
                     transfer_function=dict(num=num, den=den, delay_s=_num(idn.get("delay_s"))))
    r2, thr = _num(va.get("min_r2")), _num(va.get("threshold_r2"))
    step = (st.get("sizes") or [{}])[0]
    return dict(kind=load["kind"], label=label(load), batch=s.get("id"), completed=s.get("completed"),
                level=s.get("level"), identification=s.get("identification"),
                load=dict(kind=load["kind"],
                          mass_kg=load.get("mass_g") and load["mass_g"] / 1000,
                          radius_m=load.get("radius_mm") and load["radius_mm"] / 1000,
                          mass_note="左右対称は片側1個あたり" if load["kind"] == "symmetric" else None,
                          added_inertia_kg_m2=added_inertia(load), gravity_torque_max_N_m=gravity_torque(load)),
                model=model, bandwidth_hz=_num(fr.get("bandwidth_hz")),
                step=dict(rise_s=_num(step.get("rise_s")), overshoot_pct=_num(step.get("overshoot_pct"))),
                validation=dict(min_r2=r2, threshold_r2=thr, passed=None if r2 is None or thr is None else r2 >= thr))


SCHEMA = "motorlab.load_model.v1"
CHANGES = (("natural_frequency_hz", "固有周波数"), ("damping_ratio", "減衰比"), ("delay_s", "むだ時間"))


def load_model(root, current):
    """Machine-readable result of the three load stages, for control design.

    Each stage keeps its own identified model; the estimates (inertia,
    loop stiffness, gravity sag) and how much the model moves with load
    are what a controller for a load on this axis (e.g. a pendulum) needs."""
    stages = _stages(root, current)
    rows = [_stage_json(stages[k]) for k in ORDER if k in stages]
    est = _estimates(stages)
    js = [e["inertia_kg_m2"] for e in est if e["inertia_kg_m2"]]
    ks = [e["stiffness_N_m_per_rad"] for e in est if e.get("stiffness_N_m_per_rad")]
    inertia = None
    if js:
        mean = sum(js) / len(js)
        inertia = dict(value_kg_m2=mean, from_stages=[e["kind"] for e in est if e["inertia_kg_m2"]],
                       spread_pct=100 * (max(js) - min(js)) / mean if len(js) > 1 else None,
                       method="H=N/(Js²+D)、おもりの既知の追加慣性 m·r² による周波数応答の変化から推定（制御器の形を仮定しない）")
    base = next((r for r in rows if r["kind"] == "none"), None)
    changes = []
    for r in rows:
        if r["kind"] == "none" or not base or not base["model"] or not r["model"]:
            continue
        c = dict(kind=r["kind"], added_inertia_kg_m2=r["load"]["added_inertia_kg_m2"])
        for key, _ in CHANGES + (("bandwidth_hz", "帯域"),):
            a = base.get(key) if key == "bandwidth_hz" else base["model"].get(key)
            b = r.get(key) if key == "bandwidth_hz" else r["model"].get(key)
            c[key + "_change_pct"] = None if not a or b is None else 100 * (b - a) / a
        changes.append(c)
    all_stages = all(k in stages for k in ORDER)
    validated = bool(rows) and all(r["validation"]["passed"] for r in rows)
    claim = dict(all_stages_measured=all_stages, all_stages_validated=validated, inertia_estimated=inertia is not None,
                 identified=all_stages and validated and inertia is not None,
                 missing=[LABELS[k] for k in ORDER if k not in stages],
                 not_validated=[r["label"] for r in rows if not r["validation"]["passed"]])
    return dict(
        schema=SCHEMA, batch=current.get("id"), device=current.get("model_ref"),
        description=("無負荷・左右対称おもり・片側おもりの3段で同定した、モーター＋ドライバ（閉ループ位置サーボ）のモデルと、"
                     "おもりから推定した軸の慣性・位置ループ剛性です。各段のモデルは位置指令 θ_cmd [rad] → 実位置 θ [rad]。"),
        units=dict(inertia="kg·m²", stiffness="N·m/rad", torque="N·m", angle="rad", time="s", frequency="Hz"),
        claim=claim, stages=rows, inertia=inertia,
        stiffness_N_m_per_rad=sum(ks) / len(ks) if ks else None,
        estimates=est, load_dependence=changes,
        notes=["claim.identified は、3段すべてを計測し、各段の12（独立検証）が目安以上で、慣性を推定できた場合に true です。",
               "慣性・剛性は推定値です。剛性は K = J·ωn²（無負荷）で、位置ループを等価ばねとみなした値です。",
               "load_dependence は無負荷に対する各段のモデルの変化（%）です。小さいほど、負荷（振り子など）の反力に強い位置サーボです。",
               "振り子など取り付ける物自体の質量・重心・慣性・摩擦は含みません。別に測ってください。"])
