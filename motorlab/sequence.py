"""AUTO test sequence 03-13 for a closed-loop stepper driven in CSP at 1 ms.

The host sees one closed loop: position command 607Ah -> actual position
6064h (and 606Ch velocity). Each test is a list of relative trajectories
(the C engine starts every run from the current actual position) and an
analysis that turns the recorded rows into numbers. Moving tests return to
where they started, so nothing accumulates across the batch.

Row layout from the C engine:
    (index, t_ns, command, position, velocity, statusword, mode, 603Fh, wkc, late_ns)
"""
import cmath
import json
import math

import numpy as np

from .models import MODELS

DT = .001
SHAPES = ("Hold", "Step", "Ramp", "Sine", "Chirp", "Triangle")

FIXED = (("comm", "01", "通信確認（スレーブリセット付き）"), ("hold", "02", "励磁・保持"))
TESTS = (
    ("scale", "03", "方向・スケール（±1回転往復）"),
    ("deadband", "04", "分解能・不感帯（微小ステップ正逆）"),
    ("repeat", "05", "位置決め再現性（両側から往復）"),
    ("sweep", "06", "速度スイープ（最低〜最高rpm）"),
    ("rpm", "07", "最低・最高rpmチェック"),
    ("accel", "08", "加速度限界"),
    ("step", "09", "ステップ応答（振幅・正逆）"),
    ("freq", "10", "周波数応答（対数正弦・繰り返し）"),
    ("ident", "11", "モデル同定（09・10のデータから）"),
    ("validate", "12", "独立検証（チャープ・三角波）"),
    ("drift", "13", "最後にもう一度（変化の確認）"),
)
NAMES = {k: f"{n} {name}" for k, n, name in FIXED + TESTS}
NUMBER = {k: int(n) for k, n, _ in FIXED + TESTS}
KEYS = [k for k, _, _ in TESTS]

FREQ_RANGE_HZ = (.5, 100.)

# Detail level. Batch time is mostly a fixed cost per run (engine start,
# PREOP -> OP, enable, save: about RUN_OVERHEAD_S), so levels differ in the
# number of runs rather than in run length.
LEVELS = {
    "fine": dict(label="詳細", deadband_ratio=1.5, repeat_cycles=5, sweep_points=10,
                 accel_rises=(1000, 500, 250, 125, 64, 32, 16, 8, 4), accel_fractions=(.25, .5, 1),
                 step_sizes=(400, 100, 20), freq_points=12, freq_repeats=3),
    "standard": dict(label="標準", deadband_ratio=2, repeat_cycles=3, sweep_points=6,
                     accel_rises=(1000, 250, 64, 16, 4), accel_fractions=(.5, 1),
                     step_sizes=(400, 20), freq_points=8, freq_repeats=2),
    "coarse": dict(label="粗い", deadband_ratio=3, repeat_cycles=2, sweep_points=3,
                   accel_rises=(500, 125, 32, 8), accel_fractions=(1,),
                   step_sizes=(100,), freq_points=6, freq_repeats=2),
}
DEFAULT_LEVEL = "standard"
RUN_OVERHEAD_S = 4
# Fine-level values, kept for reference and tests.
ACCEL_RISES_MS = LEVELS["fine"]["accel_rises"]
FREQ_POINTS = LEVELS["fine"]["freq_points"]
SWEEP_POINTS = LEVELS["fine"]["sweep_points"]


def level(c):
    return LEVELS[c.get("level") or DEFAULT_LEVEL]


def validation_r2():
    try:
        value = json.loads((MODELS / "procedure.json").read_text(encoding="utf8"))["validation_r2_percent"]
        return value / 100 if type(value) is int and 1 <= value <= 100 else .9
    except (OSError, ValueError, KeyError, TypeError):
        return .9


# The C engine sends 0x0F at the start of the pre-roll and ends the run with
# exit 17 if the drive has not reported Operation Enabled (0x27) before the
# pre-roll is over. A closed-loop stepper can take several hundred ms to
# enable, so every run gets at least this much pre-roll, doubled on an
# enable timeout up to ENABLE_PRE_MAX_MS.
ENABLE_PRE_MS = 1000
ENABLE_PRE_MAX_MS = 8000
MAX_POINTS = 60000  # native MAX_POINTS: one run is at most 60 s


def context(rev, enc, noise, min_pps, max_pps, detail=DEFAULT_LEVEL):
    if detail not in LEVELS:
        raise ValueError(f"unknown level {detail}")
    q = rev / enc
    return dict(rev=rev, enc=enc, q=q, qi=math.ceil(q), noise=noise, level=detail,
                min_pps=min_pps, max_pps=max_pps, r2=validation_r2(), model=None, pre=ENABLE_PRE_MS)


def with_preroll(s, c):
    """The run as launched: pre-roll long enough for the drive to enable."""
    pre = max(s["pre"], c.get("pre", ENABLE_PRE_MS))
    total = pre + s["duration"] + s["post"]
    if total > MAX_POINTS:
        pre = max(s["pre"], pre - (total - MAX_POINTS))
    return dict(s, pre=pre)


# ---------------------------------------------------------------- trajectories
def spec(shape, *, pre=300, duration, post=400, rise, amplitude=0, rate=0, f0=0, f1=None, cycles=1, **tag):
    return dict(shape=shape, pre=int(pre), duration=int(duration), post=int(post), rise=int(rise),
                amplitude=int(amplitude), rate=int(rate), f0_mhz=int(f0), f1_mhz=int(f0 if f1 is None else f1),
                cycles=int(cycles), tag=tag)


def signal(s, profile):
    """C engine signal: relative trajectory plus the run's fixed profile values."""
    out = {k: s[k] for k in ("pre", "duration", "post", "rise", "amplitude", "rate", "f0_mhz", "f1_mhz", "cycles")}
    out.update(shape=SHAPES.index(s["shape"]), lower=profile["min_position_pulses"],
               upper=profile["max_position_pulses"], accel=profile["max_acceleration_pps2"],
               serial=profile["serial"], resolution=profile["pulses_per_rev"])
    return out


def _ramp_distance(t, d, r):
    return np.where(t < r, t * t / (2 * r), np.where(t > d - r, d - r - (d - t) ** 2 / (2 * r), t - r / 2))


def command(s):
    """Python copy of native/excitation.h signal_value (relative pulses)."""
    shape = s["shape"] if isinstance(s["shape"], str) else SHAPES[s["shape"]]
    tick = np.arange(s["pre"] + s["duration"] + s["post"])
    d, r = s["duration"] * DT, s["rise"] * DT
    t = np.clip((tick - s["pre"]) * DT, 0, d)
    a = s["amplitude"]
    if shape == "Step":
        x = np.minimum(t / r, 1)
        out = a * x * x * (3 - 2 * x)
    elif shape == "Ramp":
        out = s["rate"] * _ramp_distance(t, d, r)
    elif shape == "Triangle":
        h = d / (2 * s["cycles"])
        x = np.mod(t, 2 * h)
        x = np.where(x > h, 2 * h - x, x)
        out = a * _ramp_distance(x, h, r) / (h - r)
        out[t >= d] = 0
    elif shape in ("Sine", "Chirp"):
        f, k = s["f0_mhz"] * .001, (s["f1_mhz"] - s["f0_mhz"]) * .001 / d
        edge = np.minimum(t, d - t)
        window = np.where(edge < r, .5 * (1 - np.cos(np.pi * edge / r)), 1)
        out = a * window * np.sin(2 * np.pi * t * (f + .5 * k * t))
        out[t >= d] = 0
    else:
        out = np.zeros(len(tick))
    out[tick <= s["pre"]] = 0
    return np.rint(out)


def ramp(c, rate, *, rise=None, cruise=None, pre=300, post=500, **tag):
    v = abs(rate)
    if rise is None:  # reach the top speed in about 1 s
        rise = min(2000, max(20, round(1000 * v / c["max_pps"])))
    if cruise is None:  # 30 encoder counts of travel, at least 0.8 s, at most 20 s
        cruise = min(20000, max(800, math.ceil(30 * c["q"] * 1000 / v)))
    return spec("Ramp", pre=pre, duration=2 * rise + cruise, post=post, rise=rise, rate=rate,
                speed=v, dir=1 if rate > 0 else -1, **tag)


def sweep_speeds(c):
    lo, hi = c["min_pps"], c["max_pps"]
    if lo >= hi:
        return [hi]
    return sorted({int(round(x)) for x in np.geomspace(lo, hi, level(c)["sweep_points"])})


def step_amplitudes(c):
    rev, qi = c["rev"], c["qi"]
    return sorted({max(8 * qi, rev // d) for d in level(c)["step_sizes"]})


def frequencies(c=None):
    n = level(c)["freq_points"] if c else FREQ_POINTS
    return [int(round(1000 * f)) for f in np.geomspace(*FREQ_RANGE_HZ, n)]


def sine_amplitude(c, f_hz):
    w = 2 * math.pi * f_hz
    cap = min(c["rev"] / 20, .5 * c["max_pps"] / w, 500 * c["rev"] / (w * w))
    return int(max(8 * c["q"], cap))


def freq_repeats(c):
    return level(c).get("freq_repeats", 1)


def sine(c, f_mhz, repeat=0):
    f = f_mhz / 1000
    rise = max(50, math.ceil(2000 / f))          # two-cycle taper
    flat = max(1000, math.ceil(5000 / f))        # five full cycles
    return spec("Sine", duration=2 * rise + flat, post=300, rise=rise, amplitude=sine_amplitude(c, f),
                f0=f_mhz, frequency_hz=f, repeat=repeat)


def accel_speeds(c):
    return sorted({max(c["min_pps"], int(c["max_pps"] * k)) for k in level(c)["accel_fractions"]})


def plan_static(key, c):
    rev, qi = c["rev"], c["qi"]
    if key == "scale":
        return [spec("Step", pre=500, duration=2500, post=500, rise=1000, amplitude=s * rev, dir=s)
                for s in (1, -1)]
    if key == "deadband":
        sizes, a = [], 1.
        while not sizes or sizes[-1] < max(8 * qi, 10):
            n = int(round(a))
            if not sizes or n > sizes[-1]:
                sizes.append(n)
            a *= level(c)["deadband_ratio"]
        return [spec("Step", duration=600, rise=50, amplitude=s * n, size=n, dir=s) for n in sizes for s in (1, -1)]
    if key == "repeat":
        size = max(10 * qi, rev // 10)
        return [spec("Step", pre=200, duration=1000, post=500, rise=300, amplitude=s * size, size=size, dir=s, cycle=i)
                for i in range(level(c)["repeat_cycles"]) for s in (1, -1, -1, 1)]
    if key == "sweep":
        return [ramp(c, s * v) for v in sweep_speeds(c) for s in (1, -1)]
    if key == "rpm":
        return [ramp(c, s * v, rise=1000, cruise=2000, end=end)
                for end, v in (("min", c["min_pps"]), ("max", c["max_pps"])) for s in (1, -1)]
    if key == "step":
        return [spec("Step", duration=1000, rise=2, amplitude=s * n, size=n, dir=s)
                for n in step_amplitudes(c) for s in (1, -1)]
    if key == "freq":
        return [sine(c, f, r) for r in range(freq_repeats(c)) for f in frequencies(c)]
    if key == "validate":
        if not c.get("model"):
            return []
        chirp = spec("Chirp", duration=8000, post=300, rise=500, amplitude=sine_amplitude(c, 20),
                     f0=1000, f1=40000, kind="chirp")
        tri = spec("Triangle", duration=6000, post=300, rise=300, amplitude=max(10 * qi, rev // 10),
                   cycles=3, kind="triangle")
        return [chirp, tri]
    if key == "drift":
        n = step_amplitudes(c)[0]
        return [spec("Step", duration=1000, rise=2, amplitude=s * n, size=n, dir=s) for s in (1, -1)]
    return []


def planned_runs(key, c, done):
    """(runs in this test, exact). 08 stops early at each speed, so its
    count is the most it can still take."""
    if key == "ident":
        return 0, True
    if key == "validate" and not c.get("model"):
        return 2, False
    if key != "accel":
        return len(plan_static(key, c)), True
    total = 0
    for v in accel_speeds(c):
        trials = [x for x in done if x["spec"]["tag"]["speed"] == v]
        pairs = [trials[i:i + 2] for i in range(0, len(trials), 2)]
        failed = any(len(p) == 2 and not all(x["metrics"].get("accel_ok") for x in p) for p in pairs)
        total += len(trials) if failed else 2 * len(level(c)["accel_rises"])
    return total, False


def estimate(key, c):
    """(runs, seconds) for one test at this level; 08 counts its maximum."""
    if key == "ident":
        return 0, 0
    if key == "accel":
        runs = [spec("Ramp", pre=200, duration=2 * r + 300, post=400, rise=r, rate=1)
                for _ in accel_speeds(c) for r in level(c)["accel_rises"] for _ in (1, -1)]
    elif key == "validate":
        runs = plan_static(key, dict(c, model=c.get("model") or True))
    else:
        runs = plan_static(key, c)
    runs = [with_preroll(s, c) for s in runs]
    return len(runs), sum((s["pre"] + s["duration"] + s["post"]) / 1000 + RUN_OVERHEAD_S for s in runs)


def plan_next(key, c, done):
    """Next trajectory for this test, or None when the test is complete."""
    if key != "accel":
        runs = plan_static(key, c)
        return runs[len(done)] if len(done) < len(runs) else None
    # Each trial is an out-and-back pair at the same acceleration, so the
    # axis returns. Raise the acceleration at each speed until a pair fails.
    for v in accel_speeds(c):
        trials = [x for x in done if x["spec"]["tag"]["speed"] == v]
        if len(trials) % 2:
            back = dict(trials[-1]["spec"], rate=-trials[-1]["spec"]["rate"])
            back["tag"] = dict(back["tag"], dir=-back["tag"]["dir"])
            return back
        if trials and not all(x["metrics"].get("accel_ok") for x in trials[-2:]):
            continue
        k = len(trials) // 2
        if k >= len(level(c)["accel_rises"]):
            continue
        rise = level(c)["accel_rises"][k]
        return spec("Ramp", pre=200, duration=2 * rise + 300, post=400, rise=rise, rate=v,
                    speed=v, dir=1, accel_pps2=v * 1000 / rise)
    return None


# ---------------------------------------------------------------- per-run analysis
def _first(mask, start=0):
    idx = np.flatnonzero(mask[start:])
    return int(idx[0] + start) if len(idx) else None


def analyze_run(s, rows, c):
    a = np.asarray(rows, dtype=float).reshape(-1, 10) if len(rows) else np.zeros((0, 10))
    total = s["pre"] + s["duration"] + s["post"]
    m = dict(samples=len(a), complete=len(a) == total)
    if len(a) < 10:
        return m
    t = (a[:, 1] - a[0, 1]) * 1e-9
    u = a[:, 2] - a[0, 2]
    y = a[:, 3] - a[0, 3]
    v = a[:, 4]
    sw = a[:, 5].astype(int)
    err = a[:, 7].astype(int)
    fault = np.flatnonzero(((sw & 0x4f) == 0x08) | (err != 0))
    m["alarm"] = bool(len(fault))
    if len(fault):
        i = int(fault[0])
        m.update(alarm_at_s=float(t[i]), alarm_code=f"0x{err[i]:04X}", alarm_statusword=f"0x{sw[i]:04X}")
    e = u - y
    m.update(peak_error_pulse=float(np.max(np.abs(e))), rms_error_pulse=float(np.sqrt(np.mean(e * e))),
             peak_speed_pps=float(np.max(np.abs(v))))
    pre = min(s["pre"], len(a) - 1)
    k = max(1, min(100, s["pre"] // 2, s["post"] // 2))
    y0 = float(np.mean(y[max(0, pre - k):pre + 1]))
    if not m["complete"]:
        return m
    yend = float(np.mean(y[-k:]))
    delta = yend - y0
    m.update(delta_pulse=delta, command_pulse=float(u[-1]), final_error_pulse=delta - float(u[-1]),
             velocity_integral_pulse=float(np.sum(v) * DT))
    q, rev = c["q"], c["rev"]
    shape = s["shape"]
    if shape == "Step":
        amp = s["amplitude"]
        size = abs(amp)
        sign = 1 if amp > 0 else -1
        z = sign * (y - y0)
        m["moved"] = abs(delta) >= max(1, c["noise"])
        m["tracked"] = sign * delta > 0 and abs(delta - amp) <= max(q, .2 * size)
        if size >= 4 * q:
            thr = max(q, c["noise"] + 1)
            start = pre
            hit = _first(z >= thr, start)
            lo, hi = _first(z >= .1 * size, start), _first(z >= .9 * size, start)
            band = max(q, .02 * size)
            outside = np.flatnonzero(np.abs(z[start:] - size) > band)
            settle = None
            if len(outside) and outside[-1] + start + 1 < len(z):
                settle = float(t[outside[-1] + start + 1] - t[start])
            elif not len(outside):
                settle = 0.
            peak = int(np.argmax(z[start:]) + start)
            m.update(delay_s=float(t[hit] - t[start]) if hit is not None else None,
                     rise_s=float(t[hi] - t[lo]) if lo is not None and hi is not None and hi > lo else None,
                     overshoot_pct=float(max(0., z[peak] - size) / size * 100),
                     peak_time_s=float(t[peak] - t[start]),
                     settling_s=settle, settle_band_pulse=band)
    elif shape == "Ramp":
        rate, rise = s["rate"], s["rise"]
        c0, c1 = pre + rise, pre + s["duration"] - rise
        trim = (c1 - c0) // 10
        w = slice(c0 + trim, c1 - trim)
        if c1 - c0 - 2 * trim >= 20:
            fit = np.polyfit(t[w], y[w], 1)
            measured = float(fit[0])
            ratio = measured / rate
            ripple = float(100 * np.std(v[w]) / abs(rate))
            m.update(measured_pps=measured, measured_rpm=measured * 60 / rev, command_rpm=rate * 60 / rev,
                     speed_ratio=ratio, ripple_pct=ripple,
                     position_ripple_pulse=float(np.std(y[w] - np.polyval(fit, t[w]))),
                     stable=bool(abs(ratio - 1) <= .05 and not m["alarm"]))
        acc_w = slice(pre + max(1, rise // 10), pre + rise - max(1, rise // 10) + 1)
        if acc_w.stop - acc_w.start >= 4:
            m["measured_accel_pps2"] = float(np.polyfit(t[acc_w], v[acc_w], 1)[0])
        m["command_accel_pps2"] = rate / (rise * DT)
        # Error added by the acceleration, beyond the steady velocity lag.
        lag = abs(float(np.median(e[w]))) if c1 - c0 - 2 * trim >= 1 else 0.
        m["velocity_lag_pulse"] = lag
        m["accel_error_pulse"] = max(0., float(np.max(np.abs(e[pre:c0 + 50]))) - lag)
        if "accel_pps2" in s["tag"]:
            limit = max(rev / 50, 10 * q)
            ok = (not m["alarm"] and m["accel_error_pulse"] <= limit
                  and abs(m["final_error_pulse"]) <= max(2 * q, rev / 500)
                  and m.get("speed_ratio") is not None and abs(m["speed_ratio"] - 1) <= .05)
            m.update(accel_ok=bool(ok), accel_error_limit_pulse=limit)
    elif shape == "Sine":
        f = s["f0_mhz"] / 1000
        w = slice(pre + s["rise"], pre + s["duration"] - s["rise"])
        tw = t[w] - t[w][0]
        X = np.column_stack([np.sin(2 * np.pi * f * tw), np.cos(2 * np.pi * f * tw), np.ones(len(tw))])
        coef, res, *_ = np.linalg.lstsq(X, np.column_stack([u[w], y[w]]), rcond=None)
        U, Y = complex(coef[0, 0], coef[1, 0]), complex(coef[0, 1], coef[1, 1])
        if abs(U) > 0 and abs(Y) >= q / 2:
            H = Y / U
            resid = y[w] - X @ coef[:, 1]
            m.update(frequency_hz=f, gain=float(abs(H)), phase_deg=float(np.degrees(np.angle(H))),
                     amplitude_pulse=float(abs(U)), fit_nrmse=float(np.std(resid) / max(abs(Y), 1e-9)))
    return m


# ---------------------------------------------------------------- identification
def _expm(M):
    norm = float(np.max(np.sum(np.abs(M), axis=1)))
    s = max(0, int(math.ceil(math.log2(norm))) + 1) if norm > 0 else 0
    X = M / 2 ** s
    E, term = np.eye(len(M)), np.eye(len(M))
    for k in range(1, 20):
        term = term @ X / k
        E = E + term
    for _ in range(s):
        E = E @ E
    return E


def discretize(model):
    K, order = model["gain"], model["order"]
    if order == 0:
        return dict(A=[], B=[], C=[], D=K, delay_samples=int(round(model["delay_s"] / DT)))
    if order == 1:
        T = model["time_constant_s"]
        A, B, C = np.array([[-1 / T]]), np.array([[K / T]]), np.array([[1.]])
    else:
        wn, z = model["natural_frequency_rad_s"], model["damping_ratio"]
        A = np.array([[0, 1], [-wn * wn, -2 * z * wn]])
        B = np.array([[0], [K * wn * wn]])
        C = np.array([[1., 0]])
    n = len(A)
    M = np.zeros((n + 1, n + 1))
    M[:n, :n], M[:n, n:] = A * DT, B * DT
    E = _expm(M)
    return dict(A=E[:n, :n].tolist(), B=E[:n, n:].ravel().tolist(), C=C.ravel().tolist(), D=0.,
                delay_samples=int(round(model["delay_s"] / DT)))


def simulate(model, u):
    d = model["discrete"]
    u = np.asarray(u, float)
    k = d["delay_samples"]
    ud = np.r_[np.zeros(k), u[:len(u) - k]] if k else u
    if not d["A"]:
        return d["D"] * ud
    A, B, C = np.array(d["A"]), np.array(d["B"]), np.array(d["C"])
    x = np.zeros(len(A))
    out = np.empty(len(u))
    for i, ui in enumerate(ud):
        out[i] = C @ x
        x = A @ x + B * ui
    return out


def r2_score(y, yhat):
    sst = float(np.sum((y - np.mean(y)) ** 2))
    return 1 - float(np.sum((y - yhat) ** 2)) / sst if sst > 0 else None


def _describe(order, coef, tau):
    a0 = coef[0]
    model = dict(order=order, gain=1 / a0, delay_s=float(tau))
    if order == 1:
        model["time_constant_s"] = coef[1] / a0
    if order == 2:
        a1, a2 = coef[1], coef[2]
        wn = math.sqrt(a0 / a2)
        model.update(natural_frequency_rad_s=wn, natural_frequency_hz=wn / (2 * math.pi),
                     damping_ratio=a1 / (2 * math.sqrt(a0 * a2)))
    return model


PRIOR_DOF = 4


def _weights(points):
    """1/σ of each point's relative error from the repeated runs (1 without repeats)."""
    sig = []
    for p in points:
        g, ph = p.get("gain_std_db"), p.get("phase_std_deg")
        if p.get("n", 1) < 2 or g is None or ph is None:
            return np.ones(len(points))
        sig.append(math.hypot(g * math.log(10) / 20, math.radians(ph)))
    # A spread from 2-3 runs is itself uncertain: pool each point's variance
    # with the median over all points (PRIOR_DOF runs' worth) before weighting.
    n = np.array([p["n"] - 1 for p in points], float)
    var = np.array(sig) ** 2
    var = (n * var + PRIOR_DOF * np.median(var)) / (n + PRIOR_DOF)
    sig = np.maximum(np.sqrt(var), .01)  # 1 % floor: one quiet point must not take over the fit
    wt = 1 / sig
    return wt / np.mean(wt)


def _params(order, coef, tau):
    a0 = coef[0]
    if order == 0:
        return np.array([math.log(1 / a0), tau])
    if order == 1:
        return np.array([math.log(1 / a0), math.log(coef[1] / a0), tau])
    return np.array([math.log(1 / a0), math.log(math.sqrt(a0 / coef[2])), coef[1] / (2 * math.sqrt(a0 * coef[2])), tau])


def _response(order, p, s):
    K, tau = math.exp(p[0]), p[-1]
    if order == 0:
        den = 1
    elif order == 1:
        den = math.exp(p[1]) * s + 1
    else:
        wn = math.exp(p[1])
        den = (s * s + 2 * p[2] * wn * s + wn * wn) / (wn * wn)
    return K * np.exp(-s * tau) / den


def _model(order, p):
    model = dict(order=order, gain=math.exp(p[0]), delay_s=float(p[-1]))
    if order == 1:
        model["time_constant_s"] = math.exp(p[1])
    if order == 2:
        wn = math.exp(p[1])
        model.update(natural_frequency_rad_s=wn, natural_frequency_hz=wn / (2 * math.pi), damping_ratio=float(p[2]))
    return model


def _refine(order, p, s, H, wt):
    """Levenberg-Marquardt on the weighted relative error |Hm-H|/|H|.
    The grid fit linearises the problem and steps the delay by 0.25 ms;
    this moves all parameters together to the least-squares optimum."""
    def res(q):
        e = wt * (_response(order, q, s) - H) / np.abs(H)
        return np.r_[e.real, e.imag]

    def valid(q):
        return q[-1] >= 0 and (order < 2 or q[2] > 0) and np.all(np.isfinite(q))

    r = res(p)
    cost, lam = float(r @ r), 1e-3
    for _ in range(100):
        J = np.empty((len(r), len(p)))
        for i in range(len(p)):
            h = 1e-6 * max(1e-3, abs(p[i]))
            dp = p.copy()
            dp[i] += h
            J[:, i] = (res(dp) - r) / h
        JtJ, g = J.T @ J, J.T @ r
        while lam < 1e8:
            step = np.linalg.solve(JtJ + lam * np.diag(np.diag(JtJ) + 1e-12), -g)
            q = p + step
            if valid(q):
                rq = res(q)
                if float(rq @ rq) < cost:
                    p, r, cost, lam = q, rq, float(rq @ rq), max(lam / 10, 1e-9)
                    break
            lam *= 10
        else:
            break
        if np.max(np.abs(step)) < 1e-9:
            break
    return p


def fit_frequency(points, order=None):
    """Fit K e^{-s tau} / P(s), P of order 0, 1 or 2, to measured H(jw).
    A linearised grid over the delay picks the order and a start point, then
    the parameters are refined together. Points with repeats are weighted
    by 1/σ of their spread."""
    if len(points) < 4:
        return None
    w = np.array([2 * np.pi * p["frequency_hz"] for p in points])
    H = np.array([p["gain"] * np.exp(1j * np.radians(p["phase_deg"])) for p in points])
    wt = _weights(points)
    s = 1j * w
    best = {}
    for o in ((order,) if order is not None else (0, 1, 2)):
        for tau in np.arange(0, .03, .00025):
            Hc = H * np.exp(1j * w * tau)
            cols = [np.ones_like(s), s, s * s][:o + 1]
            M = np.column_stack(cols) * (np.abs(Hc) * wt)[:, None]
            b = (1 / Hc) * np.abs(Hc) * wt
            coef = np.linalg.lstsq(np.vstack([M.real, M.imag]), np.r_[b.real, b.imag], rcond=None)[0]
            if np.any(coef <= 0):
                continue
            Hm = np.exp(-s * tau) / (np.column_stack(cols) @ coef)
            error = float(np.mean(wt ** 2 * np.abs(Hm - H) ** 2 / np.abs(H) ** 2))
            if o not in best or error < best[o][0]:
                best[o] = (error, coef, tau)
    if not best:
        return None
    lowest = min(v[0] for v in best.values())
    o = min(k for k, v in best.items() if v[0] <= 1.2 * lowest + 1e-4)  # simplest adequate model
    _, coef, tau = best[o]
    p = _params(o, coef, tau)
    try:
        p = _refine(o, p, s, H, wt)
    except np.linalg.LinAlgError:
        pass
    model = _model(o, p)
    rel = np.abs(_response(o, p, s) - H) / np.abs(H)
    model.update(source="周波数応答", fit_error=float(np.mean(rel ** 2)), fit_rms_pct=float(100 * np.sqrt(np.mean(rel ** 2))),
                 weighted=bool(np.ptp(wt) > 0))
    return model


SPREAD_KEYS = ("gain", "delay_s", "time_constant_s", "natural_frequency_hz", "damping_ratio")


def fit_spread(points, order):
    """Fit each repeat of 10 on its own: the 1σ spread of the parameters."""
    n = max((len(p.get("samples") or []) for p in points), default=0)
    fits = []
    for r in range(n):
        pts = [dict(frequency_hz=p["frequency_hz"], gain=x["gain"], phase_deg=x["phase_deg"])
               for p in points for x in p.get("samples") or [] if x["repeat"] == r]
        m = fit_frequency(pts, order)
        if m and m["order"] == order:
            fits.append(m)
    if len(fits) < 2:
        return None
    out = dict(repeats=len(fits), note="10を巡ごとに別々に同定したときのばらつき（1σ）")
    for k in SPREAD_KEYS:
        v = [m[k] for m in fits if m.get(k) is not None]
        if len(v) == len(fits):
            out[k] = float(np.std(v, ddof=1))
            out[k + "_each"] = [float(x) for x in v]
    return out


def fit_step(step_summary):
    """Fallback when the frequency response is missing: classic step estimates."""
    rows = [r for r in step_summary.get("sizes", []) if r.get("delay_s") is not None]
    if not rows:
        return None
    r = rows[0]
    tau = r["delay_s"]
    os_ = (r.get("overshoot_pct") or 0) / 100
    model = dict(order=0, gain=1., delay_s=tau, source="ステップ応答")
    if os_ > .005 and r.get("peak_time_s"):
        z = -math.log(os_) / math.sqrt(math.pi ** 2 + math.log(os_) ** 2)
        wn = math.pi / (max(r["peak_time_s"] - tau, DT) * math.sqrt(1 - z * z))
        model.update(order=2, damping_ratio=z, natural_frequency_rad_s=wn, natural_frequency_hz=wn / (2 * math.pi))
    elif r.get("rise_s"):
        model.update(order=1, time_constant_s=r["rise_s"] / 2.2)
    return model


def transfer_function(m):
    K, tau = m["gain"], m["delay_s"]
    delay = f" e^(-{tau:.4g}s)" if tau else ""
    if m["order"] == 0:
        return f"{K:.4g}{delay}"
    if m["order"] == 1:
        return f"{K:.4g}{delay} / ({m['time_constant_s']:.4g}s + 1)"
    wn, z = m["natural_frequency_rad_s"], m["damping_ratio"]
    return f"{K * wn * wn:.4g}{delay} / (s² + {2 * z * wn:.4g}s + {wn * wn:.4g})"


# ---------------------------------------------------------------- test summaries
def _val(recs, key):
    return [x["metrics"][key] for x in recs if isinstance(x["metrics"].get(key), (int, float))]


def _mean(v):
    return float(np.mean(v)) if v else None


def summarize(key, recs, c, summaries):
    rev, q = c["rev"], c["q"]
    deg = lambda p: None if p is None else p * 360 / rev
    if key == "scale":
        plus = [x["metrics"] for x in recs if x["spec"]["tag"]["dir"] > 0 and "delta_pulse" in x["metrics"]]
        minus = [x["metrics"] for x in recs if x["spec"]["tag"]["dir"] < 0 and "delta_pulse" in x["metrics"]]
        if not plus:
            return dict(ok=False, note="正方向の1回転を記録できませんでした")
        d1 = plus[0]["delta_pulse"]
        out = dict(ok=d1 > 0, forward_pulse=d1, direction="正" if d1 > 0 else "逆（設定確認）",
                   scale=abs(d1) / rev, velocity_integral_ratio=plus[0]["velocity_integral_pulse"] / d1 if d1 else None)
        if minus:
            d2 = minus[0]["delta_pulse"]
            out.update(backward_pulse=d2, pulses_per_rev_measured=(abs(d1) + abs(d2)) / 2,
                       return_error_pulse=d1 + d2, return_error_deg=deg(d1 + d2))
        return out
    if key == "deadband":
        sizes = {}
        for x in recs:
            m = x["metrics"]
            if "delta_pulse" in m:
                sizes.setdefault(x["spec"]["tag"]["size"], {})[x["spec"]["tag"]["dir"]] = m
        table = [dict(size=n, plus=d.get(1, {}).get("delta_pulse"), minus=d.get(-1, {}).get("delta_pulse"),
                      tracked=all(d.get(s, {}).get("tracked") for s in (1, -1)))
                 for n, d in sorted(sizes.items())]
        moved = [r["size"] for r in table if any(abs(r[k] or 0) >= max(1, c["noise"]) for k in ("plus", "minus"))]
        tracking = None
        for r in reversed(table):
            if not r["tracked"]:
                break
            tracking = r["size"]
        lost = [r["size"] - abs(r[k]) for r in table if tracking and r["size"] >= tracking
                for k in ("plus", "minus") if r[k] is not None]
        return dict(ok=tracking is not None, sizes=table, first_motion_pulse=min(moved, default=None),
                    min_tracking_pulse=tracking, min_tracking_deg=deg(tracking),
                    lost_motion_pulse=float(np.median(lost)) if lost else None, quantization_pulse=q)
    if key == "repeat":
        plus = _val([x for x in recs if x["spec"]["tag"]["dir"] > 0], "final_error_pulse")
        minus = _val([x for x in recs if x["spec"]["tag"]["dir"] < 0], "final_error_pulse")
        if len(plus) < 2 or len(minus) < 2:
            return dict(ok=False, note="両方向の記録が不足")
        rep = max(float(np.ptp(plus)), float(np.ptp(minus)))
        reversal = float(np.mean(plus) - np.mean(minus))
        return dict(ok=True, runs=len(plus) + len(minus), repeatability_pulse=rep, repeatability_deg=deg(rep),
                    reversal_pulse=reversal, reversal_deg=deg(reversal),
                    mean_error_plus_pulse=float(np.mean(plus)), mean_error_minus_pulse=float(np.mean(minus)))
    if key in ("sweep", "rpm"):
        points = {}
        for x in recs:
            m = x["metrics"]
            tag = x["spec"]["tag"]
            p = points.setdefault(tag["speed"], dict(speed_pps=tag["speed"], rpm=tag["speed"] * 60 / rev,
                                                    end=tag.get("end")))
            side = "plus" if tag["dir"] > 0 else "minus"
            p[side] = dict(measured_rpm=m.get("measured_rpm"), ratio=m.get("speed_ratio"), ripple_pct=m.get("ripple_pct"),
                           peak_error_pulse=m.get("peak_error_pulse"), stable=m.get("stable"), alarm=m.get("alarm"))
        table = sorted(points.values(), key=lambda p: p["speed_pps"])
        for p in table:
            p["stable"] = all((p.get(s) or {}).get("stable") for s in ("plus", "minus"))
            ripples = [(p.get(s) or {}).get("ripple_pct") for s in ("plus", "minus")]
            ripples = [r for r in ripples if r is not None]
            p["ripple_pct"] = max(ripples) if ripples else None
        stable = [p["rpm"] for p in table if p["stable"]]
        out = dict(ok=bool(stable), points=table, min_stable_rpm=min(stable, default=None),
                   max_stable_rpm=max(stable, default=None))
        if key == "sweep":
            ripple = [p["ripple_pct"] for p in table if p["ripple_pct"] is not None]
            if ripple:
                # A resonance is a local peak in ripple; low-speed ripple from
                # command quantization falls monotonically and is not one.
                limit = max(2., 2 * float(np.median(ripple)))
                r = [p["ripple_pct"] if p["ripple_pct"] is not None else 0 for p in table]
                out["resonance_rpm"] = [table[i]["rpm"] for i in range(1, len(r) - 1)
                                        if r[i] > limit and r[i] > r[i - 1] and r[i] > r[i + 1]]
                worst = max((p for p in table if p["ripple_pct"] is not None), key=lambda p: p["ripple_pct"])
                out.update(max_ripple_pct=worst["ripple_pct"], max_ripple_rpm=worst["rpm"])
        else:
            for p in table:
                out[p["end"] + "_check"] = dict(rpm=p["rpm"], stable=p["stable"],
                                                measured_rpm=[(p.get(s) or {}).get("measured_rpm") for s in ("plus", "minus")])
        return out
    if key == "accel":
        pairs = {}
        for x in recs:
            tag = x["spec"]["tag"]
            pairs.setdefault((tag["speed"], tag["accel_pps2"]), []).append(x["metrics"])
        speeds = {}
        for (v, acc), ms in sorted(pairs.items()):
            s = speeds.setdefault(v, dict(speed_pps=v, rpm=v * 60 / rev, max_ok_pps2=None,
                                          first_fail_pps2=None, reason=None))
            if len(ms) == 2 and all(m.get("accel_ok") for m in ms):
                s["max_ok_pps2"] = max(s["max_ok_pps2"] or 0, acc)
            elif s["first_fail_pps2"] is None:
                s["first_fail_pps2"] = acc
                bad = next((m for m in ms if not m.get("accel_ok")), ms[-1])
                s["reason"] = ("アラーム " + bad["alarm_code"] if bad.get("alarm") else
                               "記録不完全" if not bad.get("complete") else
                               f'加速による追加偏差 {bad.get("accel_error_pulse", 0):.0f} pulse')
        table = sorted(speeds.values(), key=lambda s: s["speed_pps"])
        for s in table:
            s["max_ok_rev_s2"] = s["max_ok_pps2"] / rev if s["max_ok_pps2"] else None
        ok = [s["max_ok_pps2"] for s in table if s["max_ok_pps2"]]
        return dict(ok=bool(ok), speeds=table, max_accel_pps2=max(ok, default=None),
                    max_accel_rev_s2=max(ok) / rev if ok else None)
    if key in ("step", "drift"):
        sizes = {}
        for x in recs:
            sizes.setdefault(x["spec"]["tag"]["size"], []).append(x["metrics"])
        table = []
        for n, ms in sorted(sizes.items()):
            row = dict(size=n, deg=deg(n))
            for k in ("delay_s", "rise_s", "overshoot_pct", "settling_s", "final_error_pulse", "peak_time_s"):
                vals = [m[k] for m in ms if isinstance(m.get(k), (int, float))]
                row[k] = _mean(vals)
            row["alarm"] = any(m.get("alarm") for m in ms)
            table.append(row)
        out = dict(ok=any(r["rise_s"] is not None for r in table), sizes=table)
        rises = [r["rise_s"] for r in table if r["rise_s"]]
        if len(rises) >= 2:
            out["nonlinearity_rise_ratio"] = rises[-1] / rises[0]
        if key == "drift":
            ref = {r["size"]: r for r in (summaries.get("step") or {}).get("sizes", [])}
            changes = {}
            for r in table:
                base = ref.get(r["size"])
                if base:
                    for k in ("delay_s", "rise_s", "overshoot_pct", "final_error_pulse"):
                        if r[k] is not None and base[k] is not None:
                            changes[k] = r[k] - base[k]
            out["change_from_09"] = changes or None
        return out
    if key == "freq":
        groups = {}
        for x in recs:
            m = x["metrics"]
            if m.get("gain"):
                groups.setdefault(round(m["frequency_hz"], 6), []).append((x, m))
        points = []
        for f, g in sorted(groups.items()):
            Hs = np.array([m["gain"] * np.exp(1j * math.radians(m["phase_deg"])) for _, m in g])
            Hm = complex(np.mean(Hs))  # average the complex response, then spread around it
            rel = np.degrees(np.angle(Hs / Hm))
            gdb = 20 * np.log10(np.abs(Hs))
            p = dict(frequency_hz=f, gain=abs(Hm), gain_db=20 * math.log10(abs(Hm)), phase_deg=math.degrees(cmath.phase(Hm)),
                     amplitude_pulse=float(np.mean([m["amplitude_pulse"] for _, m in g])), run=g[0][0]["run"], n=len(g))
            if len(g) > 1:
                p.update(gain_std_db=float(np.std(gdb, ddof=1)), phase_std_deg=float(np.std(rel, ddof=1)))
            p["samples"] = [dict(repeat=x["spec"]["tag"].get("repeat", 0), run=x["run"], gain=m["gain"], gain_db=float(d),
                                 rel_phase_deg=float(r)) for (x, m), d, r in zip(g, gdb, rel)]
            points.append(p)
        if points:  # unwrap phase along frequency
            ph = np.degrees(np.unwrap(np.radians([p["phase_deg"] for p in points])))
            for p, value in zip(points, ph):
                p["phase_deg"] = float(value)
                for x in p["samples"]:
                    x["phase_deg"] = float(value + x.pop("rel_phase_deg"))
        bw = None
        limit = 1 / math.sqrt(2)
        for a, b in zip(points, points[1:]):
            if a["gain"] >= limit > b["gain"]:
                la, lb = math.log10(a["frequency_hz"]), math.log10(b["frequency_hz"])
                bw = 10 ** (la + (a["gain"] - limit) / (a["gain"] - b["gain"]) * (lb - la))
                break
        peak = max(points, key=lambda p: p["gain"], default=None)
        res = peak if peak and peak["gain"] > 1.05 else None
        spread = [p for p in points if p.get("n", 1) > 1]
        return dict(ok=len(points) >= 4, points=points, bandwidth_hz=bw, repeats=max((p["n"] for p in points), default=0),
                    gain_std_db_max=max((p["gain_std_db"] for p in spread), default=None),
                    phase_std_deg_max=max((p["phase_std_deg"] for p in spread), default=None),
                    bandwidth_note=None if bw else ("−3 dBに届かず（帯域は最高試験周波数以上）" if points else "未計測"),
                    resonance_hz=res and res["frequency_hz"], resonance_db=res and res["gain_db"])
    if key == "validate":
        rows = []
        for x in recs:
            m = x["metrics"]
            rows.append(dict(kind=x["spec"]["tag"]["kind"], run=x["run"], r2=m.get("r2"), rmse_pulse=m.get("rmse_pulse")))
        scores = [r["r2"] for r in rows if r["r2"] is not None]
        if not c.get("model"):
            return dict(ok=False, note="11でモデルが得られなかったため検証なし")
        return dict(ok=bool(scores) and min(scores) >= c["r2"], runs=rows, min_r2=min(scores, default=None),
                    threshold_r2=c["r2"])
    return {}


def identify(c, summaries, records):
    """11: fit the closed-loop model and score it on the 09 step runs."""
    model = fit_frequency((summaries.get("freq") or {}).get("points", []))
    if model is None and summaries.get("step"):
        model = fit_step(summaries["step"])
    if model is None:
        return dict(ok=False, note="09・10のデータが不足し同定できません"), None
    if model.get("source") == "周波数応答":
        model["uncertainty"] = fit_spread(summaries["freq"]["points"], model["order"])
    model["discrete"] = discretize(model)
    model["transfer_function"] = transfer_function(model)
    scores = []
    for x in records.get("step", []):
        if x.get("rows") is not None and len(x["rows"]):
            a = np.asarray(x["rows"], float)
            u, y = a[:, 2] - a[0, 2], a[:, 3] - a[0, 3]
            r2 = r2_score(y, simulate(model, u))
            if r2 is not None:
                scores.append(r2)
    model["training_r2"] = min(scores) if scores else None
    out = dict(ok=True, **{k: v for k, v in model.items() if k != "discrete"}, discrete=model["discrete"])
    return out, model


def score_validation(x, c):
    """12: predict the run with the identified model."""
    model = c.get("model")
    rows = x.get("rows")
    if not model or rows is None or not len(rows):
        return
    a = np.asarray(rows, float)
    u, y = a[:, 2] - a[0, 2], a[:, 3] - a[0, 3]
    yhat = simulate(model, u)
    x["metrics"].update(r2=r2_score(y, yhat), rmse_pulse=float(np.sqrt(np.mean((y - yhat) ** 2))))


def _g(v, unit="", d=4):
    if v is None:
        return "—"
    if isinstance(v, float):
        v = float(f"{v:.{d}g}")
    return f"{v}{(' ' + unit) if unit else ''}"


def test_brief(key, sm):
    """One line of what a test measured, shown whether or not it met its check."""
    if not sm:
        return ""
    if sm.get("note") and len(sm) <= 2:
        return sm["note"]
    if key == "scale":
        return f'1回転 {_g(sm.get("pulses_per_rev_measured"), "pulse")} ／ 方向 {sm.get("direction") or "—"} ／ 往復差 {_g(sm.get("return_error_pulse"), "pulse")}'
    if key == "deadband":
        return f'最小動作 {_g(sm.get("first_motion_pulse"), "pulse")} ／ 最小追従 {_g(sm.get("min_tracking_pulse"), "pulse")} ／ ロストモーション {_g(sm.get("lost_motion_pulse"), "pulse")}'
    if key == "repeat":
        return f'再現性 {_g(sm.get("repeatability_pulse"), "pulse")} ／ 反転差 {_g(sm.get("reversal_pulse"), "pulse")}'
    if key == "sweep":
        return (f'安定 {_g(sm.get("min_stable_rpm"))}〜{_g(sm.get("max_stable_rpm"), "rpm")} ／ リップル最大 {_g(sm.get("max_ripple_pct"), "%", 3)}'
                f' ／ 安定 {sum(1 for p in sm.get("points") or [] if p.get("stable"))}/{len(sm.get("points") or [])} 点')
    if key == "rpm":
        out = []
        for end, name in (("min", "最低"), ("max", "最高")):
            chk = sm.get(end + "_check")
            if chk:
                meas = [m for m in chk["measured_rpm"] if m is not None]
                out.append(f'{name} {_g(chk["rpm"], "rpm")} → 実測 {"・".join(_g(abs(m), "", 4) for m in meas) or "—"} rpm'
                           f'（{"安定" if chk["stable"] else "不安定"}）')
        return " ／ ".join(out)
    if key == "accel":
        parts = [f'{_g(x["rpm"], "rpm")}: {_g(x["max_ok_rev_s2"], "rev/s²", 3)}' for x in sm.get("speeds") or []]
        return f'最大 {_g(sm.get("max_accel_rev_s2"), "rev/s²", 3)}' + (" ／ " + "、".join(parts) if parts else "")
    if key in ("step", "drift"):
        r = (sm.get("sizes") or [{}])[0]
        line = (f'{_g(r.get("size"), "pulse")}: 初動 {_g(r.get("delay_s") and r["delay_s"] * 1000, "ms", 3)} ／ 立上り {_g(r.get("rise_s") and r["rise_s"] * 1000, "ms", 3)}'
                f' ／ オーバーシュート {_g(r.get("overshoot_pct"), "%", 3)} ／ 整定 {_g(r.get("settling_s") and r["settling_s"] * 1000, "ms", 3)}')
        if key == "drift" and sm.get("change_from_09"):
            ch = sm["change_from_09"]
            line += f' ／ 09からの変化 立上り {_g(ch.get("rise_s") and ch["rise_s"] * 1000, "ms", 2)}・最終偏差 {_g(ch.get("final_error_pulse"), "pulse", 2)}'
        return line
    if key == "freq":
        return (f'−3 dB帯域 {_g(sm.get("bandwidth_hz"), "Hz", 3)}' + ("" if sm.get("bandwidth_hz") else f'（{sm.get("bandwidth_note")}）')
                + f' ／ 共振 {_g(sm.get("resonance_hz"), "Hz", 3)} ／ {len(sm.get("points") or [])} 点'
                + (f' × {sm["repeats"]}巡（ばらつき最大 ±{_g(sm.get("gain_std_db_max"), "dB", 2)}・±{_g(sm.get("phase_std_deg_max"), "°", 2)}）'
                   if (sm.get("repeats") or 0) > 1 else ""))
    if key == "ident":
        if not sm.get("ok"):
            return sm.get("note") or ""
        line = f'{sm.get("transfer_function") or "—"} ／ 学習 R² {_g(sm.get("training_r2"), "", 3)}'
        u = sm.get("uncertainty") or {}
        parts = [f'{name} {_g(sm.get(k) and sm[k] * k_, unit, 3)} ±{_g(u.get(k) and u[k] * k_, "", 2)}'
                 for k, name, unit, k_ in (("natural_frequency_hz", "固有周波数", "Hz", 1), ("damping_ratio", "減衰比", "", 1),
                                           ("delay_s", "むだ時間", "ms", 1000), ("time_constant_s", "時定数", "ms", 1000))
                 if sm.get(k) is not None and u.get(k) is not None]
        if parts:
            line += f' ／ {"・".join(parts)}（{u["repeats"]}巡のばらつき 1σ）'
        return line
    if key == "validate":
        runs = sm.get("runs") or []
        return (" ／ ".join(f'{x["kind"]} R² {_g(x["r2"], "", 3)}' for x in runs)
                + f'（目安 {_g(sm.get("threshold_r2"), "", 2)} 以上）') if runs else sm.get("note") or ""
    return ""


# ---------------------------------------------------------------- system model rows
def model_items(summaries, c, item):
    rev = c["rev"]
    s = lambda k: summaries.get(k) or {}
    out = []

    def add(key, name, value, unit, source, detail=None, empty=None):
        # empty: (source, detail) when the test ran but there is no value:
        # "none" = looked for and not found, "not_applicable" = does not apply.
        if value is None and empty:
            source, detail = empty
        elif value is None:
            source, detail = "unknown", detail or "未計測"
        out.append(item(key, name, value, unit, source, detail))

    sc = s("scale")
    add("pulses_per_rev_measured", "1回転あたりの実移動量", sc.get("pulses_per_rev_measured"), "pulse/rev", "measured",
        f'方向 {sc.get("direction")} ／ 6064h・606Ch積分比 {sc.get("velocity_integral_ratio") or 0:.4f}')
    add("return_error", "±1回転の往復差（ロストモーション）", sc.get("return_error_pulse"), "pulse", "measured")
    db = s("deadband")
    add("first_motion", "最小動作量（位置が変わる最小指令）", db.get("first_motion_pulse"), "pulse", "measured")
    add("min_tracking", "最小追従移動量（正逆とも指令どおり）", db.get("min_tracking_pulse"), "pulse", "measured",
        f'量子化 {c["q"]:.3g} pulse')
    add("lost_motion", "不感帯・ロストモーション", db.get("lost_motion_pulse"), "pulse", "measured")
    rp = s("repeat")
    add("repeatability", "一方向位置決め再現性", rp.get("repeatability_pulse"), "pulse", "measured",
        f'{rp.get("runs")} 回')
    add("reversal", "反転差（両方向の平均位置の差）", rp.get("reversal_pulse"), "pulse", "measured")
    sw = s("sweep")
    add("min_stable_speed", "最低安定速度（スイープ内）", sw.get("min_stable_rpm"), "rpm", "measured")
    add("max_stable_speed", "最高安定速度（スイープ内）", sw.get("max_stable_rpm"), "rpm", "measured")
    add("speed_ripple", "速度リップル最大（606Ch標準偏差）", sw.get("max_ripple_pct"), "%", "measured",
        f'{sw.get("max_ripple_rpm") or 0:.4g} rpm で最大')
    n_sweep = len(sw.get("points") or [])
    add("resonance_speed", "共振候補速度（リップル増大）", sw.get("resonance_rpm") or None, "rpm", "derived",
        empty=n_sweep and ("none", f'スイープ {n_sweep} 点でリップルの山なし'
                           + ("（点が少ないと見逃すことがあります。標準・詳細で確認）" if n_sweep < 5 else "")))
    rc = s("rpm")
    for end, name in (("min", "最低rpmチェック"), ("max", "最高rpmチェック")):
        chk = rc.get(end + "_check")
        add("rpm_" + end + "_check", name, chk and chk["rpm"], "rpm", "measured",
            chk and ("安定" if chk["stable"] else "不安定") + f' ／ 実測 {chk["measured_rpm"]}')
    ac = s("accel")
    add("max_acceleration", "最大加速度（全速度で最大）", ac.get("max_accel_rev_s2"), "rev/s²", "measured")
    add("acceleration_by_speed", "速度ごとの最大加速度",
        [dict(rpm=x["rpm"], max_rev_s2=x["max_ok_rev_s2"], fail=x["reason"]) for x in ac.get("speeds", [])] or None,
        "rpm, rev/s²", "measured")
    st = s("step")
    first = (st.get("sizes") or [{}])[0]
    add("step_delay", "初動時間（指令→最初のエンコーダ変化）", first.get("delay_s"), "s", "measured")
    add("step_rise", "立上り時間 10–90%", first.get("rise_s"), "s", "measured")
    add("step_overshoot", "オーバーシュート", first.get("overshoot_pct"), "%", "measured")
    add("step_settling", "整定時間", first.get("settling_s"), "s", "measured")
    n_step = len(st.get("sizes") or [])
    add("step_nonlinearity", "振幅による立上りの変化（大/小）", st.get("nonlinearity_rise_ratio"), "倍", "derived",
        empty=n_step and ("not_applicable", "振幅が1つのため比較なし（粗い）。標準・詳細で測定"
                          if n_step < 2 else "立上りを測れた振幅が2つ未満"))
    fr = s("freq")
    add("frequency_response", "周波数応答（ゲイン・位相）", fr.get("points") or None, "Hz, 1, dB, deg", "measured",
        f'{len(fr.get("points") or [])} 点')
    add("bandwidth", "位置制御帯域（−3 dB）", fr.get("bandwidth_hz"), "Hz", "derived", fr.get("bandwidth_note"))
    peak = max(fr.get("points") or [], key=lambda p: p["gain"], default=None)
    add("resonance", "共振周波数（ゲインピーク）", fr.get("resonance_hz"), "Hz", "derived",
        f'{fr.get("resonance_db") or 0:.2f} dB',
        empty=peak and ("none", f'ゲインの山なし（最大 {peak["gain_db"]:.2f} dB at {peak["frequency_hz"]:.3g} Hz、'
                                f'基準 +0.42 dB）。よく減衰した応答'))
    idn = s("ident")
    validated = s("validate").get("ok")
    src = "identified" if validated else "candidate"
    add("model_order", "同定モデルの次数", idn.get("order"), "", src, idn.get("source"))
    add("gain", "応答ゲイン", idn.get("gain"), "1", src)
    u = idn.get("uncertainty") or {}
    spread = lambda k, unit, scale=1: (f'ばらつき ±{u[k] * scale:.2g} {unit}（10を{u["repeats"]}巡、1σ）'
                                       if u.get(k) is not None else None)
    add("delay", "むだ時間（モデル）", idn.get("delay_s"), "s", src, spread("delay_s", "ms", 1000))
    add("time_constant", "時定数", idn.get("time_constant_s"), "s", src,
        empty=idn.get("order") in (0, 2) and ("not_applicable", f'{idn["order"]}次モデルのため時定数なし'
                                             + ("。固有周波数・減衰比を参照" if idn["order"] == 2 else "")))
    add("damping_ratio", "減衰比", idn.get("damping_ratio"), "1", src, spread("damping_ratio", ""))
    add("natural_frequency", "固有周波数", idn.get("natural_frequency_hz"), "Hz", src, spread("natural_frequency_hz", "Hz"))
    add("transfer_function", "伝達関数", idn.get("transfer_function"), "", src)
    add("discrete_model", "離散時間モデル（1 ms, ZOH）", idn.get("discrete"), "A,B,C,遅れ", src)
    add("validation", "独立検証 R²（最小）", s("validate").get("min_r2"), "1", "measured",
        f'合格基準 {c["r2"]:.2f}')
    dr = s("drift")
    add("drift", "試験前後の変化（13−09）", dr.get("change_from_09"), "s, %, pulse", "measured")
    return out
