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
    return (ra.get("key"), json.dumps(ra.get("asset"), sort_keys=True)) == (rb.get("key"), json.dumps(rb.get("asset"), sort_keys=True))


def compare(root, current):
    """Latest batch of each load stage for this drive, with derived values."""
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
    cols = [dict(kind=k, label=label(stages[k].get("load")), id=stages[k].get("id"),
                 completed=stages[k].get("completed")) for k in ORDER if k in stages]
    rows = []
    for key, name, unit, scale, digits in METRICS:
        vals = [_value(stages[c["kind"]], key) for c in cols]
        if any(v is not None for v in vals):
            rows.append(dict(key=key, name=name, unit=unit,
                             values=[None if v is None else float(f"{v * scale:.{digits}g}") for v in vals]))
    derived = []
    base = stages.get("none")
    for kind in ("symmetric", "single"):
        s = stages.get(kind)
        dj = added_inertia(s and s.get("load"))
        if not s or not base or not dj:
            continue
        name = LABELS[kind]
        j0, used = base_inertia(base, s, dj)
        if not j0 or j0 <= 0:
            why = ("10 周波数応答で負荷による変化が見える点が足りません。おもりを重く・半径を大きくするか、細かさを上げてください"
                   if used < 2 else "推定値が正になりませんでした（応答のばらつき）")
            derived.append(dict(name=f"慣性モーメント（{name}から）", value=None, unit="kg·m²", note=why))
            continue
        derived.append(dict(name=f"慣性モーメント（{name}から）", value=float(f"{j0:.4g}"), unit="kg·m²",
                            note=f"推定：H=N/(Js²+D) で、おもりの追加慣性 {dj:.3g} kg·m² による変化から算出（10の {used} 点）"))
        wn0 = _value(base, "natural_frequency")
        if wn0:
            k = j0 * (2 * math.pi * wn0) ** 2
            derived.append(dict(name=f"位置ループ剛性（{name}から）", value=float(f"{k:.4g}"), unit="N·m/rad",
                                note="推定：K = J·ωn²（無負荷の固有周波数）"))
            if kind == "single":
                tq = gravity_torque(s.get("load"))
                rev = s.get("pulses_per_rev") or 0
                derived.append(dict(name="片側おもりの重力トルク（最大）", value=float(f"{tq:.4g}"), unit="N·m",
                                    note="m·g·r（アーム水平時）"))
                if rev:
                    derived.append(dict(name="重力による位置ずれ（推定）", value=float(f"{tq / k * rev / (2 * math.pi):.3g}"),
                                        unit="pulse", note="重力トルク ÷ 剛性。実測は02・05の値と比べてください"))
    kind = (current.get("load") or {}).get("kind", "none")
    nxt = NEXT.get(kind)
    return dict(columns=cols, rows=rows, derived=derived,
                next=dict(kind=nxt, label=LABELS[nxt]) if nxt else None,
                missing=[LABELS[k] for k in ORDER if k not in stages])
