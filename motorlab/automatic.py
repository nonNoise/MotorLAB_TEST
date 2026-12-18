"""AUTO: 01 通信 → 02 保持 → 03〜13 (selectable), one start button.

A failed run or test is recorded and the batch moves on. Only the stop
button, a lost screen, an unconfirmed stop, or a failure of 01/02 ends it.
"""
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from .hardware import COMMAND_MIN, COMMAND_MAX
from .runner import Conflict, write_json
from .models import asset_folder
from . import loads, batch_report, export, hardware, sequence, system_model

DEFAULT_MIN_RPM = 1
DEFAULT_MAX_RPM = 1000
INT_MAX = 2147483647


def motor_velocity(scan, ref, rev):
    """Model-mapped maximum velocity from this scan (shown only)."""
    objects = ref.get("details", {}).get("sdo_objects", {})
    info = dict(pps=None, sdo=None, raw_6080=objects.get("6080:00", {}).get("raw_number"),
                raw_607f=objects.get("607F:00", {}).get("raw_number"))
    entry = scan.get("configured_limits", {}).get("max_velocity", {})
    if entry.get("source") == "scanned" and type(entry.get("value")) is int and rev and entry.get("unit") in ("pulse/s", "rpm"):
        value = entry["value"]
        info.update(sdo=entry.get("sdo"), value=value, unit=entry["unit"],
                    pps=value if entry["unit"] == "pulse/s" else value * rev // 60)
    return info


def test_options(model=None):
    return [dict(key=k, name=sequence.NAMES[k]) for k in sequence.KEYS]


def select_tests(model, tests):
    keys = sequence.KEYS
    if tests is None:
        return list(keys)
    if not isinstance(tests, list) or any(t not in keys for t in tests):
        raise Conflict("試験の選択を確認してください。")
    return [k for k in keys if k in tests]


def select_level(value):
    if value is None:
        return sequence.DEFAULT_LEVEL
    if value not in sequence.LEVELS:
        raise Conflict("計測の細かさを確認してください。")
    return value


def level_options(rev, enc, min_pps, max_pps):
    """Per level: label and (runs, seconds) of each test, for the estimate."""
    out = []
    for key, lv in sequence.LEVELS.items():
        c = sequence.context(rev, enc, 0, min_pps, max_pps, key)
        out.append(dict(key=key, label=lv["label"],
                        estimate={k: list(sequence.estimate(k, c)) for k in sequence.KEYS}))
    return out


def rpm_to_pps(text, rev):
    if not text or not rev:
        return None
    pps = int(Decimal(text) * rev / 60)
    return pps if pps > 0 else None


def offer(hw, report, fixture=None, feedback_rpm='', explore=False, *, characterize=False, one_rev=False, min_rpm=''):
    refs = report.get("inventory", [])
    if len(refs) != 1 or not refs[0]["known"] or "communication" not in refs[0]["tests"]:
        return None
    ref = refs[0]
    plan = dict(token=uuid.uuid4().hex, characterize=characterize, scan=ref["scan"], motion=None, fixture=fixture,
                feedback_rpm=feedback_rpm, min_rpm=min_rpm, test_options=test_options(), tests=list(sequence.KEYS),
                level=sequence.DEFAULT_LEVEL, levels=[], fixed_seconds=0)
    scan = hw.scanned
    res = scan.get("resolution", {})
    rev = res.get("command_per_rev", {}).get("value")
    enc = res.get("encoder_per_rev", {}).get("value")
    plan["motor_velocity"] = motor_velocity(scan, ref, rev)
    center = scan.get("position_pulse")
    loop = scan.get("drive_parameters", {}).get("loop_mode", {}).get("value")
    mode = hw.model["communication"]["setup"]["mode"]["value"]
    missing = []
    if not rev or not COMMAND_MIN <= rev <= COMMAND_MAX:
        missing.append("指令分解能")
    if not enc or enc < 1:
        missing.append("エンコーダ分解能")
    if loop != 2:
        missing.append("閉ループ確認")
    if scan.get("mode_mask") is None or not scan["mode_mask"] & (1 << (mode - 1)):
        missing.append("CSP対応")
    if center is None:
        missing.append("現在位置 6064")
    try:
        if not 0 <= int(str(report["devices"][0].get("serial")), 0) <= 0xffffffff:
            raise ValueError
    except ValueError:
        missing.append("シリアル")
    if not {"hold", "relative_move"}.issubset(ref["tests"]):
        missing.append("保持・移動対応")
    if missing:
        return dict(plan, reason="未確認項目　" + "、".join(missing),
                    guidance=(f"scan: command_per_rev={rev} [{COMMAND_MIN}..{COMMAND_MAX}], "
                              f"encoder_per_rev={enc} (>0), loop_mode={loop} (=2), "
                              f"mode_mask={scan.get('mode_mask')} (bit {mode - 1}), position_pulse={center} (必須)").replace("None", "null"))
    if hw.base_profile.get("move_pulses") is not None:
        return dict(plan, reason="外部プロファイルを優先。移動は個別試験を使用してください。")
    q = (rev + enc - 1) // enc
    # The C engine records these envelope values; nothing is limited by them.
    plan["motion"] = dict(pulses_per_rev=rev, encoder_per_rev=enc, center=center, move_pulses=2 * q,
                          max_acceleration_pps2=INT_MAX, max_travel_pulses=INT_MAX // 4,
                          max_velocity_pps=INT_MAX // 4, max_following_pulses=INT_MAX // 4)
    plan["max_rpm_pps"] = rpm_to_pps(feedback_rpm, rev) or DEFAULT_MAX_RPM * rev // 60
    plan["min_rpm_pps"] = rpm_to_pps(min_rpm, rev) or max(1, DEFAULT_MIN_RPM * rev // 60)
    if plan["min_rpm_pps"] > plan["max_rpm_pps"]:
        plan["min_rpm_pps"], plan["max_rpm_pps"] = plan["max_rpm_pps"], plan["min_rpm_pps"]
    plan["resolution"] = res
    plan["levels"] = level_options(rev, enc, plan["min_rpm_pps"], plan["max_rpm_pps"])
    # 01 (slave reset, OP) and 02 (hold): about half a minute.
    plan["fixed_seconds"] = 30
    return plan



def write_results_pdf(folder):
    """results.pdf: the 14 page with its graphs. A failure never stops the batch."""
    from . import batch_pdf
    tmp = folder / "results.pdf.tmp"
    try:
        batch_pdf.render(folder, tmp)
        tmp.replace(folder / "results.pdf")
        return True
    except Exception:  # noqa: BLE001 - the PDF is a convenience copy of saved data
        tmp.unlink(missing_ok=True)
        return False

DEMO_NOTICE = "デモ（模擬軸）の合成データです。実測値ではありません。"

class Batch:
    def __init__(self, r, plan):
        self.id = "AUTO-" + uuid.uuid4().hex
        self.plan = dict(plan)
        self.tests = list(plan.get("tests") or sequence.KEYS)
        self.root = r.root
        self.simulated = bool(getattr(r, "simulated", False))
        inv = (r.discovery or {}).get("inventory") or [{}]
        self.sdo_objects = (inv[0].get("details") or {}).get("sdo_objects", {})
        self.object_dictionary = inv[0].get("object_dictionary")
        self.active = True
        self.cancelled = False
        self.waiting_for_screen = False
        self.completed = False
        self.termination = None
        self.failure_class = None
        self.message = "自動計測中"
        self.key = "comm"
        self.step = 1
        self.label = sequence.NAMES["comm"]
        self.route = [1, 2] + [sequence.NUMBER[k] for k in self.tests]
        self.history = []          # every run, JSON-safe
        self.records = {}          # key -> [dict(spec, metrics, run, rows)]
        self.summaries = {}        # key -> summary
        self.status = {}           # key -> running / done / failed / skipped / interrupted
        self.failures = []
        self.skipped = []
        self.current = None        # spec of the run in progress
        self.conditions = None
        self.drive_status = None
        self.ctx = None
        self.due = 0
        self.identification = "NOT_VALIDATED"
        self.approval = dict(step="計測開始", fixture_confirmed=True, limits_confirmed=True,
                             at=datetime.now(timezone.utc).isoformat(), batch=self.id, plan=self.plan)
        r.events = [self.approval]

    # ------------------------------------------------------------ view / save
    def _run_progress(self):
        """Runs done / planned, in the current test and over the whole batch."""
        if not self.ctx:
            return dict(runs_in_test=0, runs_planned=0, runs_exact=True, batch_runs=0, batch_planned=0)
        here, exact = (sequence.planned_runs(self.key, self.ctx, self.records.get(self.key, []))
                       if self.key in sequence.KEYS else (0, True))
        done = sum(len(self.records.get(k, [])) for k in self.tests)
        planned = sum(len(self.records.get(k, [])) if self.status.get(k) in ("done", "failed", "skipped")
                      else sequence.planned_runs(k, self.ctx, self.records.get(k, []))[0] for k in self.tests)
        return dict(runs_in_test=len(self.records.get(self.key, [])), runs_planned=here, runs_exact=exact,
                    batch_runs=done, batch_planned=planned)

    def view(self):
        return dict(id=self.id, active=self.active, completed=self.completed, message=self.message,
                    label=self.label, key=self.key, step=self.step, route=self.route, tests=list(self.tests),
                    names={k: sequence.NAMES[k] for k in ("comm", "hold", *sequence.KEYS)},
                    status=dict(self.status), summaries=self.summaries, conditions=self.conditions,
                    history=[x.copy() for x in self.history], failures=[x.copy() for x in self.failures],
                    skipped=list(self.skipped), termination=self.termination, failure_class=self.failure_class,
                    drive_status=self.drive_status, identification=self.identification,
                    fixture=self.plan.get("fixture"), min_rpm_pps=self.plan.get("min_rpm_pps"),
                    load=self.plan.get("load") or dict(kind="none"), load_label=loads.label(self.plan.get("load")),
                    simulated=self.simulated,
                    max_rpm_pps=self.plan.get("max_rpm_pps"),
                    level=sequence.LEVELS[self.plan.get("level") or sequence.DEFAULT_LEVEL]["label"],
                    pulses_per_rev=(self.plan.get("motion") or {}).get("pulses_per_rev"),
                    **self._run_progress(),
                    waiting_for_screen=self.waiting_for_screen,
                    briefs={k: sequence.test_brief(k, self.summaries.get(k)) for k in self.tests},
                    system_model=self.system_model())

    def system_model(self):
        rev = (self.plan.get("motion") or {}).get("pulses_per_rev")
        return system_model.derive(self, self.root, self.sdo_objects, rev, self.object_dictionary)

    def save(self, r):
        folder = r.root / self.id
        folder.mkdir(exist_ok=True)
        data = dict(self.view(), approval=self.approval, model_ref=r.hw.ref, measurement_scope="current_batch")
        load_model = None
        if not self.active:
            # The three load stages together; the inertia estimate replaces "算出不可".
            load_model = loads.load_model(r.root, data)
            self.load_estimate = load_model.get("inertia")
            data = dict(self.view(), approval=self.approval, model_ref=r.hw.ref, measurement_scope="current_batch")
        first = not (folder / "summary.json").exists()
        write_json(folder / "summary.json", data)
        if first:
            batch_report.begin(r.root, folder, data)
        if not self.active:
            # Demo output says so in every file: synthetic, never a measurement.
            demo = dict(simulated=True, notice=DEMO_NOTICE) if self.simulated else {}
            write_json(folder / "System_Model.json", dict(batch=self.id, model_ref=r.hw.ref, termination=self.termination,
                                                          items=data["system_model"], tests=self.summaries,
                                                          failures=data["failures"], **demo))
            write_json(folder / "load_model.json", dict(load_model, **demo))
            if self.ctx:
                write_json(folder / "motor_model.json", dict(export.motor_model(
                    self.id, datetime.now(timezone.utc).isoformat(), self.ctx, self.summaries,
                    self.identification, r.hw.ref, load_model), **demo))
                try:
                    plots = export.plots(self.ctx, self.summaries, self.records)
                except (ValueError, KeyError, TypeError, IndexError, ZeroDivisionError) as exc:
                    plots = dict(error=str(exc))
                write_json(folder / "plots.json", plots)
            batch_report.finish(r.root, folder, data)
            write_results_pdf(folder)
            archive = asset_folder(r.root, r.hw.ref) / "automatic"
            archive.mkdir(exist_ok=True)
            write_json(archive / (self.id + ".json"), data)

    # ------------------------------------------------------------ lifecycle
    def finish(self, r, message, failed=False):
        self.active = False
        self.completed = not failed
        self.message = message
        self.current = None
        if failed:
            self.failure_class = getattr(r.hw, "meta", {}).get("failure_class") or "INTERRUPTED"
            if self.key:
                self.status[self.key] = "interrupted"
        self.termination = "interrupted" if failed else (
            "validated" if self.identification == "VALIDATED" else "model_incomplete")
        r.state = "ABORTED" if failed else "RESULT"
        r.revision = uuid.uuid4().hex
        try:
            self.save(r)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.completed = False
            r.state = "ABORTED"
            self.message += f" ／ 一覧保存失敗 {exc}"

    def manual_action(self, r, action):
        raise Conflict("手回し工程はありません。")

    def cancel(self, r):
        self.cancelled = True
        if r.hw.process:
            r.hw.request_stop()
            self.message = "停止要求済み"
            r.revision = uuid.uuid4().hex
        else:
            self.finish(r, "停止しました。次の計測は開始しません。", True)

    def start(self, r):
        """Start 01 (called once by the workbench)."""
        self.status["comm"] = "running"
        self._launch(r, fixed=True)

    def _launch(self, r, fixed=False):
        h = r.hw
        try:
            self.drive_status = None
            if not fixed:
                h.passed = max(h.passed, 2)
            self.conditions = h.signal.copy() if h.series else dict(samples=h.target_count)
            r.events = [self.approval, dict(step=self.label, conditions=self.conditions)]
            self.save(r)
            h.start(r)
            r.revision = uuid.uuid4().hex
        except (Conflict, OSError, ValueError, KeyError, TypeError) as exc:
            if fixed:
                return self.finish(r, f"{self.label} 開始中止 ／ {exc}", True)
            self._failed_run(r, f"開始できません ／ {exc}")

    def _failed_run(self, r, reason):
        self.failures.append(dict(label=self.label, test=self.key, run=r.hw.run_id, reason=reason))
        self.skipped.append(f"{self.label} ／ {reason}")
        self.records.setdefault(self.key, []).append(
            dict(spec=self.current, metrics=dict(complete=False, error=reason), run=r.hw.run_id, rows=None))
        r.state = "RESULT"
        self.due = time.monotonic() + .4

    # ------------------------------------------------------------ main loop
    def tick(self, r):
        h = r.hw
        try:
            if h.process:
                h.tick(r)
                if h.process:
                    return
                self.drive_status = h.meta.get("drive_status")
                if self.cancelled or h.cancelled:
                    cause = "停止ボタン" if self.cancelled else getattr(h, "stop_cause", None) or "停止要求"
                    return self.finish(r, f"{self.label} 停止（{cause}） ／ {h.stop}", True)
                if h.blocked:
                    return self.finish(r, f"{self.label} 停止未確認 ／ {h.message} ／ {h.stop} {h.save_error or ''}", True)
                ok = r.state == "RESULT"
                self.history.append(dict(label=self.label, test=self.key, run=h.run_id, ok=ok, analysis=h.analysis,
                                         message=h.message, summary=h.summary, drive_status=self.drive_status,
                                         conditions=self.conditions))
                if self.key in ("comm", "hold"):
                    if not ok:
                        return self.finish(r, f"{self.label} 失敗 ／ {h.message}", True)
                    self.status[self.key] = "done"
                elif not ok and self._enable_timeout(r):
                    pass
                else:
                    self._record(r, ok)
                r.state = "RESULT"
                self.save(r)
                self.due = time.monotonic() + .4
            elif time.monotonic() - r.last_seen > hardware.AUTO_LINK_TIMEOUT_S:
                self.finish(r, f"画面の通信断（{hardware.AUTO_LINK_TIMEOUT_S} 秒以上）により中断", True)
            elif time.monotonic() - r.last_seen > hardware.AUTO_LINK_WAIT_S:
                # Do not start motion while the screen is silent; wait for it.
                self.waiting_for_screen = True
            elif time.monotonic() >= self.due:
                self.waiting_for_screen = False
                self.advance(r)
        except (Conflict, OSError, ValueError, KeyError, TypeError, IndexError, ZeroDivisionError) as exc:
            if h.process:
                self.cancel(r)
                return
            if not self.active:
                return
            if self.key in ("comm", "hold", None):
                return self.finish(r, f"自動計測中断 ／ {exc}", True)
            self.failures.append(dict(label=self.label, test=self.key, run=h.run_id, reason=f"解析・進行エラー {exc}"))
            self.status[self.key] = "failed"
            self.skipped.append(f"{self.label} ／ {exc} ／ 次の試験へ")
            r.state = "RESULT"
            self._next_test(r)

    def _enable_timeout(self, r):
        """exit 17 before any motion: the drive did not reach Operation Enabled
        within the pre-roll. Run the same step again with a longer pre-roll."""
        h = r.hw
        pre = self.current["pre"]
        if h.exit_code != 17 or len(h.rows) > pre or self.ctx["pre"] >= sequence.ENABLE_PRE_MAX_MS:
            return False
        self.ctx["pre"] = min(sequence.ENABLE_PRE_MAX_MS, max(self.ctx["pre"], pre) * 2)
        self.history[-1]["ok"] = False
        self.skipped.append(f'{self.label} ／ 励磁待ち {pre} ms で運転可（0x27）にならず ／ '
                            f'励磁待ちを {self.ctx["pre"]} ms にして再実行')
        return True

    def _record(self, r, ok):
        h = r.hw
        rows = list(h.rows)
        metrics = sequence.analyze_run(self.current, rows, self.ctx)
        rec = dict(spec=self.current, metrics=metrics, run=h.run_id, rows=rows)
        if self.key == "validate":
            sequence.score_validation(rec, self.ctx)
        self.records.setdefault(self.key, []).append(rec)
        self.history[-1]["metrics"] = metrics
        if not ok:
            reason = h.message
            if metrics.get("alarm"):
                reason += f' ／ ドライブアラーム {metrics["alarm_code"]}（次の走行前に自動解除）'
            self.failures.append(dict(label=self.label, test=self.key, run=h.run_id, reason=reason))

    def advance(self, r):
        h = r.hw
        device = r.discovery["devices"][0]
        p = self.plan["motion"]
        if self.key == "comm":
            if not p:
                self.skipped.append("02〜13 ／ " + (self.plan.get("reason") or "移動条件なし"))
                return self.finish(r, "01 通信確認のみ完了")
            h.apply_hold(dict(p, fixture_checked=True, limits_checked=True,
                              pa002=h.scanned["drive_parameters"]["loop_mode"]["value"]))
            h.profile["hold_guard"] = dict(center=p["center"], serial=int(str(device["serial"]), 0))
            h.kind = 1
            self.key, self.step, self.label = "hold", 2, sequence.NAMES["hold"]
            self.status["hold"] = "running"
            return self._launch(r, fixed=True)
        if self.key == "hold":
            if not h.hold_result:
                return self.finish(r, "02 保持結果がありません", True)
            h.apply_motion(dict(p, approved=True, allow_characterization=True,
                                min_position_pulses=-INT_MAX, max_position_pulses=INT_MAX), device)
            h.passed = 2
            noise = max(h.rest_reference["span"] if h.rest_reference else 0, h.hold_result["span"])
            self.ctx = sequence.context(p["pulses_per_rev"], p["encoder_per_rev"], noise,
                                        self.plan["min_rpm_pps"], self.plan["max_rpm_pps"],
                                        self.plan.get("level") or sequence.DEFAULT_LEVEL)
            self.key = None
            return self._next_test(r)
        self._continue_test(r)

    def _next_test(self, r):
        keys = self.tests
        i = keys.index(self.key) + 1 if self.key in keys else 0
        if i >= len(keys):
            return self._complete(r)
        self.key = keys[i]
        self.step = sequence.NUMBER[self.key]
        self.label = sequence.NAMES[self.key]
        self.status[self.key] = "running"
        self.records.setdefault(self.key, [])
        if self.key == "ident":
            self._identify()
            self.save(r)
            return self._next_test(r)
        if self.key == "validate" and not self.ctx.get("model"):
            if "ident" not in self.tests:
                self._identify()
            if not self.ctx.get("model"):
                self.status["validate"] = "skipped"
                self.skipped.append(f"{self.label} ／ 同定モデルがないため省略")
                return self._next_test(r)
        self._continue_test(r)

    def _identify(self):
        summary, model = sequence.identify(self.ctx, self.summaries, self.records)
        self.summaries["ident"] = summary
        self.ctx["model"] = model
        self.status["ident"] = "done" if model else "failed"
        if not model:
            self.skipped.append(f'{sequence.NAMES["ident"]} ／ {summary.get("note")}')

    def _continue_test(self, r):
        h = r.hw
        done = self.records[self.key]
        spec = sequence.plan_next(self.key, self.ctx, done)
        if spec is not None:
            spec = sequence.with_preroll(spec, self.ctx)
        if spec is None:
            summary = sequence.summarize(self.key, done, self.ctx, self.summaries)
            self.summaries[self.key] = summary
            self.status[self.key] = "done" if summary.get("ok") else "failed"
            if self.key == "validate":
                self.identification = "VALIDATED" if summary.get("ok") else "REJECTED"
            return self._next_test(r)
        self.current = spec
        tag = spec["tag"]
        detail = (f'{tag["size"]} pulse' if "size" in tag else
                  f'{tag["speed"] * 60 / self.ctx["rev"]:.4g} rpm' if "speed" in tag else
                  f'{tag["frequency_hz"]:.3g} Hz' if "frequency_hz" in tag else tag.get("kind", ""))
        if "accel_pps2" in tag:
            detail += f' {tag["accel_pps2"] / self.ctx["rev"]:.4g} rev/s²'
        if "frequency_hz" in tag and sequence.freq_repeats(self.ctx) > 1:
            detail += f'（{tag.get("repeat", 0) + 1}/{sequence.freq_repeats(self.ctx)}巡目）'
        sign = {1: " 正", -1: " 逆"}.get(tag.get("dir"), "")
        self.label = f"{sequence.NAMES[self.key]} · {len(done) + 1}走目 {detail}{sign}"
        h.series = dict(recipe=self.key, custom=True, shape=spec["shape"], index=0, results=[], config={},
                        plans=[dict(signal=sequence.signal(spec, h.profile), point=None)],
                        encoder=self.ctx["enc"], noise=self.ctx["noise"], dt=sequence.DT)
        h.kind = 2
        h.run_id = None
        h.rows = []
        self._launch(r)

    def _complete(self, r):
        self.key = None
        bad = [k for k in self.tests if self.status.get(k) in ("failed", "skipped")]
        msg = "自動計測終了" + (f" ／ 目安に届かない・省略 {len(bad)} 試験（結果はすべて記録）" if bad else "")
        self.finish(r, msg)
