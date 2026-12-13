"""Deterministic, virtual-time feedback. Never imports or accesses EtherCAT."""
import numpy as np

TESTS = [
    dict(id="T001", name="静止安定性", mode="position", fixture="none", signal="hold", target=0.0, unit="rad", purpose="静止中の位置のばらつきを確認します。"),
    dict(id="T005", name="位置ステップ応答", mode="position", fixture="none", signal="step", target=0.5, unit="rad", purpose="指令角度に対する立上り・整定・偏差を確認します。"),
    dict(id="T006", name="速度ステップ応答", mode="velocity", fixture="none", signal="step", target=2.0, unit="rad/s", purpose="速度指令に対する応答と定常偏差を確認します。"),
    dict(id="T013", name="慣性負荷・位置応答", mode="position", fixture="symmetric", signal="step", target=0.5, unit="rad", purpose="左右対称のおもりを取り付け、負荷による応答の変化を確認します。"),
    dict(id="T014", name="慣性負荷・速度応答", mode="velocity", fixture="symmetric", signal="step", target=2.0, unit="rad/s", purpose="同じ負荷で速度応答を確認します。取付状態も再確認してください。"),
    dict(id="T025", name="重力負荷・角度保持", mode="position", fixture="single", signal="hold", target=0.3, unit="rad", purpose="右側だけにおもりを取り付け、保持時の偏差を確認します。単一角度のデモです。"),
]


def simulate(test, config):
    """Samples at 1 ms virtual intervals; NOT an actual 1 kHz RT loop."""
    t = np.arange(round(config["duration_s"] * 1000)) / 1000
    target = config["target"]
    load = 0 if test["fixture"] == "none" else config["mass_g"] / 1000 * (config["radius_mm"] / 1000) ** 2
    tau = 0.11 + load * 1300
    if test["signal"] == "step":
        cmd = np.where(t >= 0.8, target, 0.0)
        elapsed = np.maximum(0, t - 0.82)
        fb = target * (1 - np.exp(-elapsed / tau))
    else:
        cmd = np.full(t.shape, target)
        fb = np.full(t.shape, target - (load * 8 if test["fixture"] == "single" else 0))
    fb += 0.0006 * np.sin(t * 89) + 0.0002 * np.sin(t * 217)
    return np.column_stack((np.arange(len(t)), t, cmd, fb, cmd - fb)).tolist()


def analyze(samples, test, complete):
    if not samples:
        return []
    a = np.asarray(samples)
    t, cmd, fb, error = a[:, 1], a[:, 2], a[:, 3], a[:, 4]
    unit = test["unit"]
    metrics = []

    def metric(key, label, value, units, reason=None):
        metrics.append(dict(key=key, label=label, value=None if value is None else float(value), unit=units, reason=reason))

    metric("rms_error", "追従誤差 RMS", np.sqrt(np.mean(error**2)), unit)
    if test["signal"] == "hold":
        metric("mean", "保持位置の平均", np.mean(fb), unit)
        metric("std", "位置の標準偏差", np.std(fb), unit)
        metric("peak_to_peak", "Peak-to-peak", np.ptp(fb), unit)
    else:
        delta = cmd[-1] - cmd[0]
        y = (fb - np.mean(fb[t < 0.7])) / delta if abs(delta) > 1e-12 else np.zeros(len(t))
        crossings = [np.flatnonzero((t >= 0.8) & (y >= level)) for level in (0.1, 0.9)]
        rise = (t[crossings[1][0]] - t[crossings[0][0]]) if all(len(c) for c in crossings) and complete else None
        metric("rise_time", "立上り時間 10–90%", rise, "s", None if rise is not None else "未完了・閾値未達・変化量ゼロ")
        outside = np.flatnonzero((t >= 0.8) & (np.abs(1 - y) > 0.02))
        settled_at = t[outside[-1] + 1] if len(outside) and outside[-1] + 1 < len(t) else None
        settling = settled_at - 0.8 if settled_at is not None and t[-1] - settled_at >= 0.3 and complete and abs(delta) > 1e-12 else None
        metric("settling_time", "整定時間 ±2% / 0.3 s", settling, "s", None if settling is not None else "未完了または整定未達")
        metric("steady_error", "定常偏差（終端0.5 s）", np.mean(error[t >= t[-1] - 0.5]) if complete else None, unit, None if complete else "中断のため未確定")
    return metrics
