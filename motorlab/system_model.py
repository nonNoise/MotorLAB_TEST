"""System model for one AUTO batch.

Combines what EtherCAT reports directly (SDO objects, object dictionary)
with quantities that are not in the dictionary and are derived from the
measured runs of this batch. Every item says where its value came from;
a missing value is None with a reason, never a guess.
"""
import json
import math
from statistics import median

# Physical constants need torque or current feedback. The current PDO has
# neither, so these stay unknown and are reported as such.
NOT_DERIVABLE = (
    ("inertia", "慣性モーメント", "kg·m²"),
    ("friction", "摩擦トルク", "N·m"),
    ("torque_constant", "トルク定数", "N·m/A"),
    ("resistance", "巻線抵抗", "Ω"),
    ("inductance", "巻線インダクタンス", "H"),
    ("back_emf", "逆起電力定数", "V·s/rad"),
)
NO_TORQUE = "PDOにトルク・電流がないため算出不可"


def item(key, name, value, unit, source, detail=None):
    return dict(key=key, name=name, value=value, unit=unit, source=source, detail=detail)


def _metrics(history, recipe=None, label=None):
    for x in history:
        m = x.get("metrics")
        if not m:
            continue
        if recipe and x.get("recipe") != recipe:
            continue
        if label and label not in x.get("label", ""):
            continue
        yield x, m


def _values(history, key, recipe=None):
    out = []
    for x, m in _metrics(history, recipe):
        v = m.get(key)
        if isinstance(v, list):
            out.extend((x["run"], n) for n in v if isinstance(n, (int, float)) and math.isfinite(n))
        elif isinstance(v, (int, float)) and math.isfinite(v):
            out.append((x["run"], v))
    return out


def _runs(pairs):
    runs = sorted({run for run, _ in pairs})
    return runs if len(runs) <= 3 else [*runs[:2], f"他 {len(runs) - 2} 走"]


def frequency_response(history):
    points = {}
    for x, m in _metrics(history):
        f, g = m.get("frequency_hz"), m.get("gain")
        if isinstance(f, (int, float)) and isinstance(g, (int, float)) and f > 0 and g > 0:
            points[f] = dict(frequency_hz=f, gain=g, gain_db=20 * math.log10(g),
                             phase_deg=m.get("phase_deg"), run=x["run"])
    return [points[f] for f in sorted(points)]


def bandwidth(points):
    """First -3 dB crossing of the closed-loop position gain, interpolated in log f."""
    limit = 1 / math.sqrt(2)
    for a, b in zip(points, points[1:]):
        if a["gain"] >= limit > b["gain"]:
            la, lb = math.log10(a["frequency_hz"]), math.log10(b["frequency_hz"])
            k = (a["gain"] - limit) / (a["gain"] - b["gain"])
            return 10 ** (la + k * (lb - la))
    return None


def identified(root, history):
    """Latest identification run; a candidate is kept even if not validated."""
    for x in reversed(history):
        if x.get("recipe") != "identify":
            continue
        path = root / x["run"] / "identified_model.json"
        try:
            data = json.loads(path.read_text(encoding="utf8"))
        except (OSError, ValueError):
            continue
        model = data.get("identified_model") or {}
        if any((model.get(k) or {}).get("value") is not None for k in ("gain", "discrete_model")):
            return x["run"], data.get("identification_status"), model
    return None, None, {}


def derive(batch, root, sdo_objects, rev, object_dictionary=None):
    history = batch.history
    adaptive = batch.adaptive
    out = []

    # 1. What EtherCAT reports directly.
    for address, entry in sorted((sdo_objects or {}).items()):
        value = entry.get("value")
        if value is None:
            value = entry.get("raw_number")
        out.append(item("sdo:" + address, entry.get("name") or address, value, entry.get("unit"),
                        "ethercat" if value is not None else "unknown",
                        f"SDO {address}" + ("" if value is not None else " 未取得")))
    if object_dictionary:
        out.append(item("object_dictionary", "オブジェクト辞書（全SDO）", object_dictionary.get("count"),
                        "entries", "ethercat" if object_dictionary.get("count") else "unknown",
                        object_dictionary.get("file") or object_dictionary.get("status")))

    def rpm(pps):
        return pps * 60 / rev if rev and pps is not None else None

    def measured(key, name, pairs, unit, pick=median, detail=None):
        value = pick([v for _, v in pairs]) if pairs else None
        out.append(item(key, name, value, unit, "measured" if pairs else "unknown",
                        detail or (("run " + ", ".join(_runs(pairs))) if pairs else "未計測")))
        return value

    # 2. Derived from this batch's measurements.
    passed = [c["target_pulse"] for c in batch.probe_results if c.get("passed")]
    out.append(item("min_move_pulse", "最小動作移動量", min(passed) if passed else adaptive.minimum.get("step"),
                    "pulse", "measured" if passed or "step" in adaptive.minimum else "unknown",
                    "02B探索の合格最小値"))
    measured("start_delay", "起動遅れ（指令→位置変化）", _values(history, "start_delay_s", "latency")
             or _values(history, "start_delay_s"), "s")
    for key, name in (("start", "最小起動速度"), ("stable", "最小安定速度")):
        v = adaptive.minimum.get(key)
        out.append(item("min_" + key + "_speed", name, v, "pulse/s", "measured" if v is not None else "unknown",
                        f"{rpm(v):.5g} rpm" if v is not None and rev else "未計測"))
    best = adaptive.best_speed
    out.append(item("max_practical_speed", "最高安定速度（2走確認）", best and best.get("measured_pps"),
                    "pulse/s", "measured" if best else "unknown",
                    f'{best["measured_rpm"]:.5g} rpm ／ runs {best.get("runs")}' if best else "未確定"))
    peaks = [(x["run"], x["summary"]["speed"]) for x in history if x.get("summary")]
    measured("peak_speed", "観測最高速度（606Ch瞬時値）", peaks, "pulse/s", max)
    measured("max_practical_acceleration", "最大加速度（606Ch傾き）", _values(history, "measured_accel_pps2"),
             "pulse/s²", lambda v: max(abs(n) for n in v))
    measured("max_practical_deceleration", "最大減速度（606Ch傾き）", _values(history, "measured_decel_pps2"),
             "pulse/s²", lambda v: max(abs(n) for n in v))
    measured("velocity_rise_time", "速度ステップ 10–90% 立上り", _values(history, "velocity_rise_10_90_s"), "s")
    measured("velocity_overshoot", "速度オーバーシュート", _values(history, "velocity_overshoot_pps"),
             "pulse/s", max)
    measured("stop_settling_time", "停止整定時間", _values(history, "settling_after_stop_s", "stop")
             or _values(history, "settling_after_stop_s"), "s")
    measured("stop_travel", "停止指令後の行き過ぎ", _values(history, "stop_travel_pulse", "stop")
             or _values(history, "stop_travel_pulse"), "pulse", max)
    measured("reverse_dead_time", "反転時のむだ時間（バックラッシ相当）", _values(history, "reverse_delays_s"), "s")
    measured("repeatability", "位置決め再現性（戻り位置のばらつき）", _values(history, "return_span_pulse", "repeat")
             or _values(history, "return_span_pulse"), "pulse", max)
    measured("tracking_rmse", "追従誤差 RMS（正弦・チャープ）",
             _values(history, "tracking_rmse_pulse", "sine") + _values(history, "tracking_rmse_pulse", "chirp"),
             "pulse", max)
    measured("enable_disturbance", "励磁時の位置変動", _values(history, "enable_peak_pulse"), "pulse", max)
    measured("max_following_error", "最大追従偏差（全走行）", _values(history, "peak_error_pulse"), "pulse", max)

    # Operator-specified minimum and maximum rpm, run at constant speed.
    checks = getattr(adaptive, "rpm_checks", [])
    ordered = sorted(checks, key=lambda x: x["target_pps"])
    ends = (ordered[0] if ordered else None, ordered[-1] if len(ordered) > 1 else None)
    for (key, name), c in zip((("rpm_min_check", "最低rpmチェック"), ("rpm_max_check", "最高rpmチェック")), ends):
        ok = c and c.get("stable") is True
        out.append(item(key, name, c and c.get("measured_rpm"), "rpm",
                        "measured" if c and c.get("measured_rpm") is not None else "unknown",
                        (f'指令 {c["target_rpm"]:.5g} rpm ／ {"安定" if ok else "不安定" if c.get("stable") is False else "判定不能"}'
                         f' ／ 速度σ {c.get("speed_std_pps") or 0:.4g} pulse/s ／ run {c["run"]}') if c else "未計測"))

    points = frequency_response(history)
    bw = bandwidth(points)
    out.append(item("frequency_response", "周波数応答（ゲイン・位相）", points or None, "Hz, 1, dB, deg",
                    "measured" if points else "unknown", f"{len(points)} 点" if points else "未計測"))
    out.append(item("bandwidth", "位置制御帯域（−3 dB）", bw, "Hz", "derived" if bw else "unknown",
                    "周波数応答から補間" if bw else ("−3 dBに届く点なし" if points else "未計測")))
    peak = max(points, key=lambda p: p["gain"], default=None)
    res = peak if peak and peak["gain"] > 1 else None
    out.append(item("resonance", "共振周波数（ゲインピーク）", res and res["frequency_hz"], "Hz",
                    "derived" if res else "unknown",
                    f'ピーク {res["gain_db"]:.2f} dB' if res else ("ゲイン1超の点なし" if points else "未計測")))

    run, status, model = identified(root, history)
    for key, name in (("gain", "応答ゲイン"), ("time_constant", "時定数"), ("delay", "むだ時間"),
                      ("damping_ratio", "減衰比"), ("natural_frequency", "固有周波数"),
                      ("transfer_function", "伝達関数"), ("discrete_model", "離散時間モデル"),
                      ("state_space", "状態空間モデル"), ("validation", "独立検証")):
        f = model.get(key) or {}
        v = f.get("value")
        out.append(item(key, name, v, f.get("unit"), ("identified" if status == "VALIDATED" else "candidate")
                        if v is not None else "unknown",
                        f"run {run} ／ {status}" if v is not None else "未同定"))

    for key, name, unit in NOT_DERIVABLE:
        out.append(item(key, name, None, unit, "not_derivable", NO_TORQUE))
    return out
