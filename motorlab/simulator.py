"""Demo: the real AUTO (00 scan, 01-13, 14 結果, load stages) against a
simulated axis. Nothing here touches EtherCAT, IgH or the C engine.

The axis is a PD position loop around an inertia: 40 Hz, damping 0.7 with
no load, 2 ms dead time, 4000 count/rev encoder, 10000 pulse/rev command.
The chosen load adds its point-mass inertia (m·r²), so the identified
model and the inertia estimate change like on the machine. Gravity of the
one-sided weight is not simulated. Each run varies a little like a real
axis (loop stiffness ±RUN_SPREAD, encoder noise), so repeated runs spread.
All data is synthetic."""
import math
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import numpy as np

from . import loads, sequence
from .commissioning import IDENTITY

# Not an absolute path: inventory never treats it as a real executable.
TOOL = "motorlab-sim"
ASSET = "DEMO"
J0 = 1e-4                     # simulated rotor + coupling, kg·m²
WN0, ZETA0, DELAY = 2 * math.pi * 40, .7, .002
KP = J0 * WN0 ** 2
KD = 2 * ZETA0 * math.sqrt(KP * J0)
REV, ENC = 10000, 4000
RUN_SPREAD = .01              # 1σ run-to-run change of the loop stiffness
NOISE = .3                    # 1σ position noise before quantization, in counts
# Same pace as the machine: each run waits the engine start (PREOP -> OP,
# enable; sequence.RUN_OVERHEAD_S) and then plays back in real time, so the
# demo takes as long as the estimate on the start panel. Tests raise SPEED.
SPEED = 1
DEVICE = dict(master=0, position=0, name="TLC57-E（デモ・模擬軸）", vendor_id=hex(IDENTITY["vendor_id"]),
              product_code=hex(IDENTITY["product_code"]), revision=hex(IDENTITY["revision"]), serial="1",
              flag="+", state="PREOP", dc=True)
SDO = {"0x6502": 165, "0x230C": ENC, "0x2301": 2, "0x2302": REV}


def plant(load, stiffness=1.):
    j = J0 + loads.added_inertia(load)
    m = dict(order=2, gain=1., delay_s=DELAY, natural_frequency_rad_s=math.sqrt(KP * stiffness / j),
             damping_ratio=KD / (2 * math.sqrt(KP * j)))
    m["discrete"] = sequence.discretize(m)
    return m


class Simulator:
    def __init__(self):
        self.position = 0
        self.load = dict(kind="none")
        self.lock = threading.Lock()

    def probe(self):
        return dict(ok=True, simulated=True, code="OK", checked_at=datetime.now(timezone.utc).isoformat(),
                    host="MotorLab デモ（模擬軸）", devices=[dict(DEVICE)], raw="", expected=IDENTITY,
                    executable=TOOL, exit_code=0, command="（デモ：EtherCATには接続しません）",
                    profile="今回のスキャンのみ（旧設定は使用しません）",
                    message="デモ：模擬軸を検出しました。実機の検出・運転は行いません。",
                    hint="おまかせ計測で 01〜13 を模擬軸で実行します。結果は合成データです。")

    def run(self, argv):
        """Stand-in for the ethercat CLI: SDO uploads only."""
        if argv[1] == "upload":
            key = argv[-2]
            if key == "0x6064":
                return SimpleNamespace(returncode=0, stdout=str(self.position).encode(), stderr=b"")
            if key in SDO:
                return SimpleNamespace(returncode=0, stdout=str(SDO[key]).encode(), stderr=b"")
        return SimpleNamespace(returncode=1, stdout=b"", stderr=b"demo: not simulated")

    def engine(self, session, run, args, automatic=False, signal_plan=None, **kw):
        return Engine(self, args, signal_plan)


class Engine:
    """Same interface as ipc.Engine; rows are (index, t_ns, command, position,
    velocity, statusword, mode, error, valid, late)."""
    def __init__(self, sim, args, signal_plan):
        self.sim = sim
        self.kind = args[0]
        self.signal = signal_plan
        self.code = None
        self.invalid = False
        self.stopped = False
        self.total = sum(signal_plan[k] for k in ("pre", "duration", "post")) if signal_plan else (
            args[5] if self.kind and len(args) > 5 else 4000)

    def read(self, rows):
        s = self.signal
        x = sequence.command(s) if s else np.zeros(self.total)
        rng = np.random.default_rng()
        y = sequence.simulate(plant(self.sim.load, 1 + RUN_SPREAD * rng.standard_normal()), x) if s else x
        q = REV / ENC
        yq = np.rint(np.rint(y / q + (NOISE * rng.standard_normal(len(y)) if s else 0)) * q)
        v = np.gradient(y) * 1000
        base = self.sim.position
        ready = time.monotonic() + sequence.RUN_OVERHEAD_S / SPEED
        while time.monotonic() < ready:
            if self.stopped:
                self.code = 10
                return
            time.sleep(min(.05, max(0., ready - time.monotonic())))
        start = time.monotonic()
        for i in range(self.total):
            if self.stopped:
                self.code = 10
                return
            sw = 39 if self.kind else 0x231
            rows.append((i, i * 1000000, base + int(x[i]), base + int(yq[i]), int(round(v[i])) if self.kind else 0,
                         sw, 8, 0, 3, 5))
            if i % 50 == 49:  # play back at SPEED x real time
                lag = start + (i + 1) / 1000 / SPEED - time.monotonic()
                if lag > 0:
                    time.sleep(lag)
        self.sim.position = rows[-1][3]
        self.code = 0

    def poll(self):
        return self.code

    def stop(self):
        self.stopped = True
