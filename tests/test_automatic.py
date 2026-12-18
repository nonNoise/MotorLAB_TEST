"""No hardware access. AUTO 01-13 against a simulated closed-loop axis:
second order (40 Hz, zeta 0.7), 2 ms dead time, 4000 count/rev encoder."""
import json
import math
import os
import time
from types import SimpleNamespace

import numpy as np
import pytest

from motorlab import hardware, workbench, inventory, sequence
from motorlab.runner import Conflict

PLANT = dict(order=2, gain=1., delay_s=.002, natural_frequency_rad_s=2 * math.pi * 40, damping_ratio=.7)
PLANT["discrete"] = sequence.discretize(PLANT)


@pytest.fixture
def rig(monkeypatch, tmp_path):
    monkeypatch.delenv("MOTORLAB_DEVICE_PROFILE", raising=False)
    sdo = {"0x6064": 0, "0x6502": 165, "0x230C": 4000, "0x2301": 2, "0x2302": 10000}
    device = dict(master=0, position=0, name="TLC57-E", vendor_id="0xa79", product_code="0x3000",
                  revision="1", serial="1", flag="+", state="PREOP", dc=True)
    state = SimpleNamespace(position=0, alarm=None, fail01=False, enable_ms=0)

    def read(args, **kw):
        assert args[1] in ("pdos", "upload")
        if args[-2] not in sdo:
            return SimpleNamespace(returncode=1, stderr=b"missing")
        return SimpleNamespace(returncode=0, stdout=str(sdo[args[-2]]).encode())

    def probe():
        return dict(ok=True, executable="fake", exit_code=0, devices=[device.copy()])
    calls = []
    signals = []

    class Engine:
        def __init__(self, session, run, args, automatic=False, signal_plan=None, **kw):
            assert automatic
            calls.append(args[0])
            signals.append(signal_plan)
            self.kind = args[0]
            self.signal = signal_plan
            self.code = 0
            self.invalid = False
            self.total = sum(signal_plan[k] for k in ("pre", "duration", "post")) if signal_plan else (
                args[5] if self.kind else 4000)

        def read(self, rows):
            s = self.signal
            if s and s["pre"] < state.enable_ms:
                # Still Switched On (0x0233) when the pre-roll ends: exit 17.
                for i in range(s["pre"]):
                    rows.append((i, i * 1000000, state.position, state.position, 0, 0x0233, 8, 0, 3, 5))
                self.code = 17
                return
            x = sequence.command(s) if s else np.zeros(self.total)
            y = sequence.simulate(PLANT, x) if s else x
            q = 10000 / 4000
            yq = np.rint(np.rint(y / q) * q)
            v = np.gradient(y) * 1000
            fault = state.alarm(s) if s and state.alarm else False
            base = state.position
            for i in range(self.total):
                bad = fault and i > s["pre"] + 5
                sw = 0x0208 if bad else (39 if self.kind else 0x231)
                if self.kind == 0 and state.fail01:
                    sw = 0x0208
                rows.append((i, i * 1000000, base + int(x[i]), base + int(yq[i]), int(round(v[i])), sw, 8,
                             0x2310 if bad else 0, 3, 5))
            state.position = rows[-1][3]

        def poll(self):
            return self.code

        def stop(self):
            self.code = 10

    monkeypatch.setattr(hardware, "Engine", Engine)
    monkeypatch.setattr(hardware, "probe_igh", probe)
    monkeypatch.setattr(workbench, "probe_igh", probe)
    monkeypatch.setattr(workbench, "igh_availability", lambda: dict(available=True))
    monkeypatch.setattr(inventory, "subprocess", SimpleNamespace(run=read, TimeoutExpired=TimeoutError))
    monkeypatch.setattr("pathlib.Path.is_socket", lambda self: True)
    r = workbench.WorkbenchRunner(tmp_path)

    def act(name, **kw):
        return r.action("operator-001", name, dict(revision=r.revision, **kw))
    act("backend", backend="igh")
    act("discover", characterize=True)

    def start(**kw):
        return act("auto_start", auto_token=r.auto_offer["token"], **kw)

    def tick():
        if r.hw.process:
            r.hw.reader.join()
        r.last_seen = time.monotonic()
        r.automatic.due = 0
        r.tick()

    def run(limit=2000):
        for _ in range(limit):
            if not r.automatic.active:
                return r.automatic
            tick()
        raise AssertionError("batch did not finish: " + r.automatic.label)
    return SimpleNamespace(r=r, act=act, start=start, tick=tick, run=run, calls=calls, signals=signals,
                           sdo=sdo, device=device, state=state)


def test_full_sequence_identifies_the_plant(rig):
    b = rig
    plan = b.r.auto_offer
    assert [o["key"] for o in plan["test_options"]] == sequence.KEYS
    assert plan["min_rpm_pps"] == 166 and plan["max_rpm_pps"] == 166666
    b.start(level="fine")
    batch = b.run()
    assert batch.completed, batch.message
    assert b.calls[:2] == [0, 1] and set(b.calls[2:]) == {2}
    s = batch.summaries
    status = batch.status
    assert all(status[k] == "done" for k in sequence.KEYS), status
    # 03: one revolution each way, encoder quantization only.
    assert abs(s["scale"]["pulses_per_rev_measured"] - 10000) <= 3 and s["scale"]["direction"] == "正"
    # 04: below one encoder count the axis does not follow.
    assert s["deadband"]["first_motion_pulse"] <= 3 and s["deadband"]["min_tracking_pulse"] <= 13
    assert s["repeat"]["repeatability_pulse"] <= 3
    assert s["sweep"]["max_stable_rpm"] == pytest.approx(1000, rel=.01)
    assert s["rpm"]["min_check"]["stable"] and s["rpm"]["max_check"]["stable"]
    assert s["accel"]["max_accel_rev_s2"] > 0
    # First encoder count: 2 ms dead time plus travel to one count.
    assert .002 < s["step"]["sizes"][0]["delay_s"] < .01
    # 10: closed-loop bandwidth of a 40 Hz, zeta 0.7 loop with 2 ms delay.
    assert 25 < s["freq"]["bandwidth_hz"] < 60
    ident = s["ident"]
    assert ident["order"] == 2 and ident["damping_ratio"] == pytest.approx(.7, abs=.15)
    assert ident["natural_frequency_hz"] == pytest.approx(40, rel=.2)
    assert ident["delay_s"] == pytest.approx(.002, abs=.0015)
    assert batch.identification == "VALIDATED" and s["validate"]["min_r2"] > .95
    assert s["drift"]["change_from_09"] is not None
    # Every motion run returns close to where it started.
    assert abs(b.state.position) < 50
    folder = b.r.root / batch.id
    model = json.loads((folder / "System_Model.json").read_text(encoding="utf8"))
    items = {x["key"]: x for x in model["items"]}
    if os.environ.get("SHOW_MODEL"):
        for x in model["items"]:
            if not x["key"].startswith("sdo:"):
                print(f'{x["name"]:<34} {str(x["value"])[:70]:<70} {x["unit"] or "":<10} {x["source"]}')
    assert items["sdo:2302:00"]["value"] == 10000 and items["sdo:2302:00"]["source"] == "ethercat"
    assert items["bandwidth"]["source"] == "derived" and items["transfer_function"]["source"] == "identified"
    assert items["inertia"]["source"] == "not_derivable"
    assert "システムモデル" in (folder / "report.html").read_text(encoding="utf8")
    for x in batch.history:
        assert (b.r.root / x["run"] / "samples.csv").is_file()


def test_motor_model_and_plots_for_other_programs(rig):
    b = rig
    b.start(level="coarse")
    batch = b.run()
    folder = b.r.root / batch.id
    m = json.loads((folder / "motor_model.json").read_text(encoding="utf8"))
    assert m["schema"] == "motorlab.motor_model.v1" and m["identification"] == "VALIDATED"
    rad = 2 * math.pi / 10000
    assert m["conversion"]["rad_per_command_pulse"] == pytest.approx(rad)
    mod = m["model"]
    assert mod["order"] == 2 and len(mod["transfer_function"]["den"]) == 3
    # Continuous state space reproduces the transfer function's DC gain.
    A, B, C = (np.array(mod["state_space"][k]) for k in "ABC")
    assert (C @ np.linalg.solve(-A, B)).item() == pytest.approx(mod["gain"], rel=1e-6)
    d = mod["discrete"]
    assert np.array(d["A"]).shape == (2, 2) and np.array(d["B"]).shape == (2, 1)
    assert np.array(d["C"]).shape == (1, 2) and np.array(d["D"]).shape == (1, 1)
    # Discrete step reaches the same gain.
    x, A, B, C = np.zeros((2, 1)), np.array(d["A"]), np.array(d["B"]), np.array(d["C"])
    for _ in range(2000):
        x = A @ x + B
    assert (C @ x).item() == pytest.approx(mod["gain"], rel=1e-3)
    assert m["limits"]["max_speed_rad_s"] == pytest.approx(1000 * 2 * math.pi / 60, rel=.01)
    assert m["limits"]["max_acceleration_rad_s2"] > 0 and m["frequency_response"]
    import importlib.util
    spec = importlib.util.spec_from_file_location("example", "examples/motor_model_example.py")
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    motor = example.MotorModel(folder / "motor_model.json")
    out = [motor.step(.1) for _ in range(300)]
    assert out[0] == 0 and out[-1] == pytest.approx(.1 * mod["gain"], rel=1e-2)
    p = json.loads((folder / "plots.json").read_text(encoding="utf8"))
    assert p["step"] and p["step"][0]["model"] and len(p["step"][0]["t"]) <= 600
    assert p["freq"]["model"]["f"] and p["sweep"] and p["accel"] and p["validate"]


def test_saved_results_are_listed(rig, monkeypatch):
    from motorlab import server
    b = rig
    b.start(tests=["scale"], level="coarse")
    batch = b.run()
    monkeypatch.setattr(server.runner, "root", b.r.root)
    items = server.auto_results()
    assert [x["id"] for x in items] == [batch.id]
    assert items[0]["completed"] and items[0]["level"] == "粗い" and items[0]["has_model"]
    saved = json.loads((b.r.root / batch.id / "summary.json").read_text(encoding="utf8"))
    assert saved["id"] == batch.id and not saved["active"] and saved["system_model"]


def test_results_are_kept_when_the_model_misses_the_guide(rig, monkeypatch):
    b = rig
    # An unreachable guide: 12 cannot meet it, everything is still reported.
    monkeypatch.setattr(sequence, "validation_r2", lambda: .99999)
    b.start(level="coarse")
    batch = b.run()
    assert batch.completed and batch.identification == "REJECTED"
    assert "目安に届かない" in batch.message and "不合格" not in batch.message
    briefs = batch.view()["briefs"]
    assert all(briefs[k] for k in sequence.KEYS), briefs
    assert "R²" in briefs["validate"] and "e^(" in briefs["ident"] and "rpm" in briefs["sweep"]
    m = json.loads((b.r.root / batch.id / "motor_model.json").read_text(encoding="utf8"))
    assert m["model"]["order"] == 2 and m["validation"]["min_r2"] < .99999
    html = (b.r.root / batch.id / "report.html").read_text(encoding="utf8")
    assert "モデル一致度" in html and "参考値" in html and briefs["scale"].split(" ")[0] in html


def test_results_pdf_has_graphs(rig, monkeypatch):
    from motorlab import server, batch_pdf
    b = rig
    b.start(level="coarse")
    batch = b.run()
    folder = b.r.root / batch.id
    pdf = (folder / "results.pdf").read_bytes()
    assert pdf.startswith(b"%PDF") and len(pdf) > 20000
    plots = json.loads((folder / "plots.json").read_text(encoding="utf8"))
    titles = [d.contents[1].text for d in batch_pdf.charts(plots)]
    assert any(t.startswith("09") for t in titles) and any(t.startswith("12") for t in titles)
    assert any(t.startswith("10 周波数応答・ゲイン") for t in titles)
    # batches saved before the PDF existed get one on request
    (folder / "results.pdf").unlink()
    monkeypatch.setattr(server.runner, "root", b.r.root)
    resp = server.results_pdf(batch.id)
    assert resp.media_type == "application/pdf" and (folder / "results.pdf").is_file()


def test_load_stages_like_the_demo(rig, monkeypatch):
    """無負荷 → 左右対称おもり → 片側おもり, each a full batch, compared on 14."""
    from motorlab import server, loads, batch_pdf
    b = rig
    monkeypatch.setattr(server.runner, "root", b.r.root)
    # Same PD position loop, more inertia: wn² = Kp/J, 2ζwn = Kd/J.
    j0 = 1e-4  # simulated rotor + coupling, kg·m²
    kp = j0 * (2 * math.pi * 40) ** 2
    kd = 2 * .7 * math.sqrt(kp * j0)
    ids = {}
    for kind, load in (("none", None), ("symmetric", dict(kind="symmetric", mass_g=50, radius_mm=30)),
                       ("single", dict(kind="single", mass_g=50, radius_mm=30))):
        j = j0 + loads.added_inertia(load)
        plant = dict(PLANT, natural_frequency_rad_s=math.sqrt(kp / j), damping_ratio=kd / (2 * math.sqrt(kp * j)))
        plant["discrete"] = sequence.discretize(plant)
        monkeypatch.setitem(globals(), "PLANT", plant)  # the simulated engine reads this
        if kind != "none":
            b.act("setup_reset")
            b.act("discover", characterize=True)
        b.start(level="coarse", tests=["scale", "step", "freq", "ident", "validate"], **({"load": load} if load else {}))
        batch = b.run()
        assert batch.completed and batch.view()["load"]["kind"] == kind
        ids[kind] = batch.id
    c = server.load_comparison(ids["single"])
    assert [x["kind"] for x in c["columns"]] == ["none", "symmetric", "single"] and c["next"] is None
    assert any(r["key"] == "bandwidth" and len(r["values"]) == 3 for r in c["rows"])
    est = [d for d in c["derived"] if d["name"].startswith("慣性モーメント")]
    # true value 1e-4; coarse uses few frequency points (fine: within 5 %)
    assert est and all(d["value"] and abs(d["value"] - j0) / j0 < .25 for d in est), est
    assert any(d["name"].startswith("片側おもりの重力トルク") for d in c["derived"])
    first = server.load_comparison(ids["none"])
    assert first["next"]["kind"] == "symmetric"
    summary = json.loads((b.r.root / ids["single"] / "summary.json").read_text(encoding="utf8"))
    assert "片側おもり" in summary["load_label"] and "50 g" in summary["load_label"]
    # The three stages are kept as JSON for control design.
    folder = b.r.root / ids["single"]
    lm = json.loads((folder / "load_model.json").read_text(encoding="utf8"))
    assert lm["schema"] == "motorlab.load_model.v1"
    assert [s["kind"] for s in lm["stages"]] == ["none", "symmetric", "single"]
    assert all(s["model"] and s["model"]["transfer_function"]["den"] for s in lm["stages"])
    assert lm["stages"][1]["load"]["added_inertia_kg_m2"] == pytest.approx(2 * .05 * .03 ** 2)
    assert abs(lm["inertia"]["value_kg_m2"] - j0) / j0 < .25 and lm["stiffness_N_m_per_rad"] > 0
    assert lm["claim"]["all_stages_measured"] and lm["claim"]["inertia_estimated"]
    assert lm["claim"]["identified"] == lm["claim"]["all_stages_validated"]
    assert lm["load_dependence"][0]["natural_frequency_hz_change_pct"] < 0  # more inertia, slower
    assert any(e.get("gravity_sag_rad") for e in lm["estimates"])
    mm = json.loads((folder / "motor_model.json").read_text(encoding="utf8"))
    assert mm["load"]["stage"]["kind"] == "single" and mm["load"]["inertia"] == lm["inertia"]
    items = {x["key"]: x for x in json.loads((folder / "System_Model.json").read_text(encoding="utf8"))["items"]}
    assert items["inertia"]["source"] == "load_test" and items["inertia"]["value"] > 0
    first_lm = json.loads((b.r.root / ids["none"] / "load_model.json").read_text(encoding="utf8"))
    assert not first_lm["claim"]["identified"] and first_lm["inertia"] is None
    (folder / "load_model.json").unlink()  # older batch: built on request
    server.load_model_file(ids["single"])
    assert json.loads((folder / "load_model.json").read_text(encoding="utf8"))["inertia"] == lm["inertia"]
    pdf = b.r.root / ids["single"] / "results.pdf"
    batch_pdf.render(b.r.root / ids["single"], pdf)
    assert pdf.read_bytes().startswith(b"%PDF")
    with pytest.raises(Conflict):
        loads.select(dict(kind="single", mass_g=None, radius_mm=20))


def test_selected_tests_and_rpm_range(rig):
    b = rig
    b.act("discover", characterize=True, feedback_rpm="600", min_rpm="10")
    plan = b.r.auto_offer
    assert plan["min_rpm_pps"] == 1666 and plan["max_rpm_pps"] == 100000
    with pytest.raises(Conflict):
        b.start(tests=["nope"])
    b.start(tests=["sweep", "rpm"], level="fine")
    batch = b.run()
    assert batch.completed and batch.tests == ["sweep", "rpm"]
    assert set(batch.records) == {"sweep", "rpm"}
    speeds = sorted({x["spec"]["tag"]["speed"] for x in batch.records["sweep"]})
    assert speeds[0] == 1666 and speeds[-1] == 100000 and len(speeds) == sequence.SWEEP_POINTS
    assert [x["spec"]["tag"]["speed"] for x in batch.records["rpm"]] == [1666, 1666, 100000, 100000]
    assert batch.view()["route"] == [1, 2, 6, 7]


def test_alarm_is_recorded_and_the_batch_continues(rig):
    b = rig
    # Short acceleration ramps trip the drive (603Fh 0x2310).
    b.state.alarm = lambda s: s["shape"] == 2 and s["rise"] <= 64
    b.start(tests=["accel", "step"], level="fine")
    batch = b.run()
    assert batch.completed, batch.message
    acc = batch.summaries["accel"]
    assert all(x["first_fail_pps2"] and "0x2310" in x["reason"] for x in acc["speeds"])
    assert all(x["max_ok_pps2"] == x["speed_pps"] * 1000 / 125 for x in acc["speeds"])
    assert any("0x2310" in f["reason"] for f in batch.failures)
    assert batch.status["step"] == "done"


def test_slow_enable_gets_a_longer_preroll(rig):
    b = rig
    # The drive needs 1.5 s from 0x0F to Operation Enabled.
    b.state.enable_ms = 1500
    b.start(tests=["scale", "step"])
    batch = b.run()
    assert batch.completed, batch.message
    assert batch.status["scale"] == "done" and batch.status["step"] == "done"
    assert not batch.failures
    assert batch.ctx["pre"] == 2000
    assert len([x for x in batch.history if not x["ok"]]) == 1
    assert any("励磁待ち" in x for x in batch.skipped)
    assert all(x["spec"]["pre"] >= 2000 for k in ("scale", "step") for x in batch.records[k])
    assert abs(batch.summaries["scale"]["pulses_per_rev_measured"] - 10000) <= 3


def test_run_progress_in_view(rig):
    b = rig
    b.start(tests=["scale", "accel"], level="fine")
    seen = []
    while b.r.automatic.active:
        v = b.r.automatic.view()
        if v["key"] in ("scale", "accel"):
            seen.append((v["key"], v["runs_in_test"], v["runs_planned"], v["runs_exact"], v["batch_planned"]))
        b.tick()
    scale = [x for x in seen if x[0] == "scale"]
    assert scale[0][1:4] == (0, 2, True)
    accel = [x for x in seen if x[0] == "accel"]
    assert accel[0][1:4] == (0, 2 * 3 * len(sequence.ACCEL_RISES_MS), False)
    assert all(x[1] <= x[2] for x in seen)
    v = b.r.automatic.view()
    assert v["batch_runs"] == v["batch_planned"] == len(b.r.automatic.history) - 2


@pytest.mark.parametrize("detail,runs", [("standard", 84), ("coarse", 52)])
def test_levels_cut_runs_and_still_identify(rig, detail, runs):
    b = rig
    plan = b.r.auto_offer
    est = next(x for x in plan["levels"] if x["key"] == detail)["estimate"]
    fine = next(x for x in plan["levels"] if x["key"] == "fine")["estimate"]
    assert sum(e[0] for k, e in est.items() if k != "validate") == runs
    assert sum(e[1] for e in est.values()) < .65 * sum(e[1] for e in fine.values())
    with pytest.raises(Conflict):
        b.start(level="nope")
    b.start(level=detail)
    batch = b.run()
    assert batch.completed, batch.message
    assert batch.view()["level"] == sequence.LEVELS[detail]["label"]
    ident = batch.summaries["ident"]
    assert ident["order"] == 2 and ident["natural_frequency_hz"] == pytest.approx(40, rel=.25)
    assert batch.identification == "VALIDATED"
    assert abs(b.state.position) < 50
    assert len(batch.history) - 2 <= runs + 2
    items = {x["key"]: x for x in batch.system_model()}
    assert items["time_constant"]["source"] == "not_applicable" and "2次" in items["time_constant"]["detail"]
    assert items["resonance"]["source"] == "none"
    if detail == "coarse":
        assert items["step_nonlinearity"]["source"] == "not_applicable" and "粗い" in items["step_nonlinearity"]["detail"]
    else:
        assert items["step_nonlinearity"]["value"] is not None


def test_validation_is_skipped_without_a_model(rig):
    b = rig
    b.start(tests=["validate"])
    batch = b.run()
    assert batch.completed and batch.status["validate"] == "skipped"
    assert batch.identification == "NOT_VALIDATED"


def test_01_failure_ends_the_batch(rig):
    b = rig
    b.state.fail01 = True
    b.start()
    batch = b.run()
    assert not batch.completed and b.calls == [0]
    assert "01" in batch.message


def test_short_screen_dropout_does_not_stop_auto(rig, monkeypatch):
    b = rig
    b.start(tests=["scale"])
    real = time.monotonic
    gap = [0]
    monkeypatch.setattr(time, "monotonic", lambda: real() + gap[0])
    b.tick()
    # 10 s without the screen: AUTO keeps running.
    b.r.last_seen = real()
    gap[0] = 10
    if b.r.hw.process:
        b.r.hw.reader.join()
    b.r.automatic.due = 0
    b.r.tick()
    assert not b.r.hw.cancelled and b.r.automatic.active
    gap[0] = 0
    batch = b.run()
    assert batch.completed, batch.message


def test_long_screen_dropout_names_the_cause(rig, monkeypatch):
    b = rig
    b.start(tests=["scale"])
    while not (b.r.automatic.key == "scale" and b.r.hw.process):
        b.tick()
    b.r.last_seen = time.monotonic() - 31
    b.r.hw.tick(b.r)
    assert b.r.hw.cancelled and "画面との通信断" in b.r.hw.stop_cause
    batch = b.run()
    assert not batch.completed and "画面との通信断" in batch.message


def test_auto_waits_for_the_screen_instead_of_failing(rig):
    b = rig
    b.start(tests=["scale", "step"], level="coarse")
    while not (len(b.r.automatic.records.get("scale", [])) == 2 and not b.r.hw.process):
        b.tick()
    # Screen silent for 10 s between runs: nothing is launched, nothing fails.
    n = len(b.calls)
    b.r.automatic.due = 0
    b.r.last_seen = time.monotonic() - 10
    b.r.tick()
    assert len(b.calls) == n and b.r.automatic.view()["waiting_for_screen"]
    batch = b.run()
    assert batch.completed and not batch.failures, batch.failures


def test_cancelled_start_does_not_block_later_runs(rig):
    b = rig
    b.start(tests=["scale", "step"], level="coarse")
    while not (b.r.automatic.key == "scale" and not b.r.hw.process and b.r.automatic.records.get("scale")):
        b.tick()
    h = b.r.hw
    b.r.last_seen = time.monotonic() - 31
    with pytest.raises(Conflict, match="操作画面の応答"):
        h.start(b.r)
    assert not h.blocked and not h.info()["problem"]
    b.r.last_seen = time.monotonic()
    batch = b.run()
    assert batch.completed and not batch.failures


def test_stop_button_ends_the_batch(rig):
    b = rig
    b.start(tests=["sweep"])
    for _ in range(8):
        b.tick()
    b.act("auto_stop")
    batch = b.run()
    assert not batch.completed and batch.termination == "interrupted"
    assert "停止ボタン" in batch.message


def test_reject_changed_profile_and_stale_offer(rig):
    b = rig
    old = b.r.auto_offer
    b.act("discover")
    with pytest.raises(Conflict):
        b.act("auto_start", auto_token=old["token"])
    b.start()
    b.tick()
    b.r.hw.base_profile["allow_enable"] = True
    b.tick()
    assert b.calls == [0] and b.r.state == "ABORTED"


@pytest.mark.parametrize("address,value", [("0x2302", 20000), ("0x230C", None), ("0x6064", -1)])
def test_confirm_refreshes_and_invalidates_changed_settings(rig, address, value):
    old = rig.r.auto_offer["scan"]
    if value is None:
        del rig.sdo[address]
    else:
        rig.sdo[address] = value
    with pytest.raises(Conflict, match="変化"):
        rig.start()
    assert not rig.calls and not rig.r.setup_complete
    assert rig.r.discovery["inventory"][0]["scan"] != old
    rig.act("discover")
    if value is None:
        assert not rig.r.auto_offer["motion"]
    elif address == "0x2302":
        assert rig.r.auto_offer["motion"]["pulses_per_rev"] == value
    else:
        assert rig.r.auto_offer["motion"]["center"] == value


def test_command_matches_native_shapes():
    s = sequence.spec("Step", pre=10, duration=20, post=10, rise=10, amplitude=-100)
    x = sequence.command(s)
    assert x[10] == 0 and x[20] == -100 and x[-1] == -100
    tri = sequence.spec("Triangle", pre=5, duration=400, post=5, rise=20, amplitude=50, cycles=2)
    x = sequence.command(tri)
    assert x.max() == 50 and x[-1] == 0
    ramp = sequence.spec("Ramp", pre=5, duration=1200, post=5, rise=100, rate=-1000)
    assert sequence.command(ramp)[-1] == -1100


def test_frequency_fit_recovers_known_model():
    points = []
    for f in np.geomspace(.5, 100, 12):
        s = 2j * np.pi * f
        wn, z, tau = 2 * np.pi * 30, .5, .003
        H = wn * wn * np.exp(-s * tau) / (s * s + 2 * z * wn * s + wn * wn)
        points.append(dict(frequency_hz=f, gain=abs(H), phase_deg=np.degrees(np.angle(H))))
    m = sequence.fit_frequency(points)
    assert m["order"] == 2
    assert m["natural_frequency_hz"] == pytest.approx(30, rel=.02)
    assert m["damping_ratio"] == pytest.approx(.5, abs=.02)
    assert m["delay_s"] == pytest.approx(.003, abs=.0005)


def test_refinement_leaves_the_delay_grid_and_repeats_give_a_spread():
    wn, z, tau = 2 * np.pi * 40, .7, .00213  # delay between two 0.25 ms grid steps
    resp = lambda f: (lambda s: wn * wn * np.exp(-s * tau) / (s * s + 2 * z * wn * s + wn * wn))(2j * np.pi * f)
    exact = [dict(frequency_hz=f, gain=abs(resp(f)), phase_deg=np.degrees(np.angle(resp(f)))) for f in np.geomspace(.5, 100, 6)]
    m = sequence.fit_frequency(exact)
    assert m["delay_s"] == pytest.approx(tau, abs=2e-6)
    assert m["natural_frequency_hz"] == pytest.approx(40, rel=1e-3) and m["damping_ratio"] == pytest.approx(.7, rel=1e-3)
    # 10 repeated: two sweeps with slightly different stiffness -> averaged points, spread, per-sweep fits
    c = sequence.context(10000, 4000, 1, 100, 100000, "coarse")
    recs, run = [], 0
    for r, k in enumerate((1.02, .98)):
        for f in np.geomspace(.5, 100, 6):
            s = 2j * np.pi * f
            w2 = wn * wn * k
            H = w2 * np.exp(-s * tau) / (s * s + 2 * z * wn * s + w2)
            run += 1
            recs.append(dict(run=run, spec=dict(tag=dict(repeat=r)),
                             metrics=dict(frequency_hz=f, gain=abs(H), phase_deg=np.degrees(np.angle(H)), amplitude_pulse=100)))
    sm = sequence.summarize("freq", recs, c, {})
    assert sm["repeats"] == 2 and len(sm["points"]) == 6 and sm["gain_std_db_max"] > 0
    assert all(p["n"] == 2 and len(p["samples"]) == 2 for p in sm["points"])
    ident, model = sequence.identify(c, {"freq": sm}, {})
    u = ident["uncertainty"]
    assert u["repeats"] == 2 and len(u["natural_frequency_hz_each"]) == 2
    assert u["natural_frequency_hz"] == pytest.approx(abs(np.diff(u["natural_frequency_hz_each"])[0]) / np.sqrt(2))
    assert 0 < u["natural_frequency_hz"] < 2 and "巡のばらつき" in sequence.test_brief("ident", ident)
    assert "2巡" in sequence.test_brief("freq", sm)


def test_plans_return_to_start():
    c = sequence.context(10000, 4000, 0, 166, 166666)
    for key in ("scale", "deadband", "repeat", "sweep", "rpm", "step", "freq", "drift"):
        total = sum(sequence.command(s)[-1] for s in sequence.plan_static(key, c))
        assert abs(total) <= 1, key
    for key in sequence.KEYS:
        for s in sequence.plan_static(key, c):
            assert s["pre"] + s["duration"] + s["post"] <= 60000 and s["duration"] >= 2 * s["rise"]


def test_drive_diagnostics():
    def row(i, sw=0x1237, err=0, wkc=3):
        return (i, i * 1000000, 0, 0, 0, sw, 8, err, wkc, 0)
    report = hardware.drive_report
    assert report([row(0, 0x208), row(1)], None, 0, 2)["state"] == "FAULT"
    assert report([row(0, err=42)], None, 0, 1)["error_code"] == 42
    warning = report([row(0, 0x12b7), row(1)], None, 0, 2)
    assert warning["state"] == "NO_FAULT" and warning["warning"]
    assert report([row(0, wkc=0)], None, 0, 1)["state"] == "UNKNOWN"


def test_demo_runs_the_same_auto_on_a_simulated_axis(tmp_path, monkeypatch):
    """デモ: 00 scan, AUTO 01-13 and 14 on the simulated axis; output marked as synthetic."""
    from motorlab import simulator, loads
    monkeypatch.setattr(simulator, "SPEED", 1e9)
    monkeypatch.setattr(hardware, "Engine", None)       # the C engine is never used
    monkeypatch.setattr(workbench, "probe_igh", None)   # nor the IgH probe
    r = workbench.WorkbenchRunner(tmp_path)
    assert r.simulated and r.snapshot("operator-001")["simulated"]

    def act(name, **kw):
        return r.action("operator-001", name, dict(revision=r.revision, **kw))
    ids = {}
    for kind, load in (("none", None), ("symmetric", dict(kind="symmetric", mass_g=50, radius_mm=30))):
        act("setup_reset")
        act("discover", characterize=True)
        assert r.discovery["ok"] and r.discovery["simulated"] and r.auto_offer
        act("auto_start", auto_token=r.auto_offer["token"], level="coarse",
            tests=["scale", "step", "freq", "ident", "validate"], **({"load": load} if load else {}))
        for _ in range(2000):
            if not r.automatic.active:
                break
            if r.hw.process:
                r.hw.reader.join()
            r.last_seen = time.monotonic()
            r.automatic.due = 0
            r.tick()
        batch = r.automatic
        assert batch.completed, batch.message
        ids[kind] = batch.id
        folder = tmp_path / batch.id
        assert json.loads((folder / "summary.json").read_text(encoding="utf8"))["simulated"]
        for name in ("motor_model.json", "load_model.json", "System_Model.json"):
            data = json.loads((folder / name).read_text(encoding="utf8"))
            assert data["simulated"] and "実測値ではありません" in data["notice"]
        run = json.loads((tmp_path / batch.history[-1]["run"] / "result.json").read_text(encoding="utf8"))
        assert run["simulated"] and run["backend"] == "demo"
    s = json.loads((tmp_path / ids["none"] / "summary.json").read_text(encoding="utf8"))
    assert s["summaries"]["ident"]["natural_frequency_hz"] == pytest.approx(40, rel=.25)
    # 10 runs twice; the simulated axis varies a little per run, so there is a spread
    assert s["summaries"]["freq"]["repeats"] == 2 and s["summaries"]["ident"]["uncertainty"]["repeats"] == 2
    mm = json.loads((tmp_path / ids["none"] / "motor_model.json").read_text(encoding="utf8"))
    assert mm["model"]["uncertainty"]["natural_frequency_hz"] > 0
    assert mm["frequency_response"][0]["repeats"] == 2 and mm["frequency_response"][0]["gain_std_db"] is not None
    # More inertia with the weights, like on the machine; demo never mixes with measurements.
    lm = json.loads((tmp_path / ids["symmetric"] / "load_model.json").read_text(encoding="utf8"))
    assert [x["kind"] for x in lm["stages"]] == ["none", "symmetric"]
    assert lm["load_dependence"][0]["natural_frequency_hz_change_pct"] < 0
    assert not loads._same_drive(dict(s, simulated=False), s)
    with pytest.raises(Conflict):
        act("turn_start", manual_confirmed=True)
