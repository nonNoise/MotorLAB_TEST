import csv
import hashlib
import json
import os
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .demo import TESTS, simulate, analyze

STEPS = ["模擬接続を確認", "治具の取付・調整", "原点・可動範囲を確認", "試験条件を確認"]


class Conflict(Exception):
    pass


def replace_file(source, destination):
    # Windows sync/indexing software can briefly deny replacement of a new file.
    # Bound retries; persistent errors remain visible and block progression.
    for attempt in range(6):
        try:
            source.replace(destination)
            return
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


def write_json(path, value):
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(value, f, ensure_ascii=False, indent=2, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    replace_file(tmp, path)


class DemoRunner:
    def __init__(self, root):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.owner = None
        self.last_seen = 0
        self.index = 0
        self.history = []
        self.session_id = "SESSION-" + uuid.uuid4().hex
        self.report = None
        self.run_id = None
        self.samples = []
        self.metrics = []
        self.result = None
        self.state = "SETUP"
        self.message = "各工程の調整が終わったら、OKで確認してください。"
        self.acks = []
        self.events = []
        self._prepare()

    @property
    def test(self):
        return TESTS[self.index]

    def _prepare(self):
        self.config = dict(target=self.test["target"], duration_s=4.0, radius_mm=40, mass_g=46.8)
        self._invalidate()

    def _invalidate(self):
        self.revision = uuid.uuid4().hex
        self.acks = []
        self.state = "SETUP"
        self.run_id = None
        self.samples = []
        self.metrics = []
        self.result = None
        self.events = []
        self.message = "調整・確認待ちです。すべてのOKがそろうまで計測を開始しません。"

    def own(self, client):
        now = time.monotonic()
        if self.owner and self.owner != client:
            if self.state in ("RUNNING", "SAVING") or now - self.last_seen < 5:
                raise Conflict("別のブラウザーが操作中です。この画面は閲覧専用です。")
            if self.state in ("SETUP", "READY"):
                self._invalidate()
        self.owner = client
        self.last_seen = now

    def action(self, client, action, payload):
        with self.lock:
            self.own(client)
            if payload.get("revision") != self.revision:
                raise Conflict("条件が変更されました。最新の画面で確認してください。")
            if action == "configure":
                if self.state not in ("SETUP", "READY"):
                    raise Conflict("計測準備中のみ設定を変更できます。")
                self.config = payload["config"]
                self._invalidate()
            elif action == "confirm":
                if self.state != "SETUP" or payload.get("step") != len(self.acks):
                    raise Conflict("表示中の調整工程から順に確認してください。")
                self.acks.append(STEPS[len(self.acks)])
                self.events.append(dict(event="SETUP_OK", step=self.acks[-1], revision=self.revision, at=datetime.now(timezone.utc).isoformat()))
                if len(self.acks) == len(STEPS):
                    self.state = "READY"
                    self.message = "調整・確認が完了しました。「計測開始」で模擬計測を開始します。"
            elif action == "start":
                if self.state != "READY" or len(self.acks) != len(STEPS):
                    raise Conflict("すべての調整完了・OKが必要です。")
                self.run_id = "DEMO-" + uuid.uuid4().hex
                self.data = simulate(self.test, self.config)
                self.started = time.monotonic()
                self.run_started_at = datetime.now(timezone.utc).isoformat()
                folder = self.root / self.run_id
                folder.mkdir()
                write_json(folder / "manifest.json", dict(schema_version=1, simulated=True, run_id=self.run_id, storage_status="incomplete", test=self.test, config=self.config, confirmations=self.events))
                self.state = "RUNNING"
                self.message = "模擬計測中です。表示データは実機の性能を示しません。"
            elif action in ("stop", "fault"):
                if self.state != "RUNNING":
                    raise Conflict("計測中のみ停止できます。")
                self._collect()
                self._finish(False, "通信断（模擬）" if action == "fault" else "作業者による停止")
            elif action == "retry":
                if self.state not in ("RESULT", "ABORTED"):
                    raise Conflict("結果画面から再試験してください。")
                self._invalidate()
            elif action == "next":
                if self.state != "RESULT":
                    raise Conflict("停止と保存が完了した正常結果からのみ次へ進めます。")
                if self.index + 1 < len(TESTS):
                    self.index += 1
                    self._prepare()
                else:
                    from .reports import create_report
                    self.report = create_report(self.root, [h["run_id"] for h in self.history], self.session_id)
                    self.state = "COMPLETE"
            elif action == "restart":
                if self.state != "COMPLETE":
                    raise Conflict("全工程完了後に操作してください。")
                self.index = 0
                self.history = []
                self.session_id = "SESSION-" + uuid.uuid4().hex
                self.report = None
                self._prepare()
            elif action == "resave":
                if self.state != "SAVE_FAILED":
                    raise Conflict("保存失敗時のみ再試行できます。")
                self._finish(*self.pending_finish)
            else:
                raise Conflict("未対応の操作です。")
            return self.snapshot(client)

    def _collect(self):
        count = min(len(self.data), int((time.monotonic() - self.started) * 1000))
        self.samples = self.data[:count]

    def tick(self):
        with self.lock:
            if self.state != "RUNNING":
                return
            self._collect()
            if time.monotonic() - self.last_seen > 5:
                self._finish(False, "操作画面との接続が途切れました（模擬停止）")
            elif len(self.samples) == len(self.data):
                self._finish(True, "計測・模擬停止・自動保存が完了しました。")

    def _finish(self, complete, message):
        self.state = "SAVING"
        self.pending_finish = (complete, message)
        folder = self.root / self.run_id
        self.metrics = analyze(self.samples, self.test, complete)
        result = dict(schema_version=1, simulated=True, backend="python_demo", run_id=self.run_id,
                      started_at=self.run_started_at, test=self.test, config=self.config,
                      status="MEASURED" if complete else "ABORTED", stop_status="SIMULATED_STOP_CONFIRMED",
                      storage_status="complete", quality=dict(valid=complete, source="synthetic", sample_count=len(self.samples)),
                      sample_period_s=0.001, clock="virtual, samples revealed by host monotonic elapsed time",
                      metrics=self.metrics, confirmations=self.events, message=message,
                      analysis=dict(version="demo-1", rms="all acquired samples", baseline="t < 0.7 s", step_time_s=0.8, settling_band=0.02, settling_hold_s=0.3))
        try:
            with (folder / "samples.csv.tmp").open("w", encoding="utf-8", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["seq", "time_s", "command_" + self.test["unit"].replace("/", "_"), "feedback_" + self.test["unit"].replace("/", "_"), "error_" + self.test["unit"].replace("/", "_")])
                writer.writerows([[int(row[0]), *row[1:]] for row in self.samples])
                f.flush()
                os.fsync(f.fileno())
            replace_file(folder / "samples.csv.tmp", folder / "samples.csv")
            write_json(folder / "result.json", result)
            hashes = {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in ("samples.csv", "result.json")}
            write_json(folder / "manifest.json", dict(schema_version=1, simulated=True, run_id=self.run_id, storage_status="complete", sha256=hashes, sample_count=len(self.samples)))
        except OSError as exc:
            self.state = "SAVE_FAILED"
            self.message = "保存失敗。データはメモリー内に保持しています。保存先を確認して再試行してください。 " + str(exc)
            return
        self.state = "RESULT" if complete else "ABORTED"
        self.result = result
        self.message = message
        self.history.append(dict(run_id=self.run_id, test_id=self.test["id"], name=self.test["name"], status=result["status"], count=len(self.samples)))

    def snapshot(self, client):
        with self.lock:
            if client == self.owner:
                self.last_seen = time.monotonic()
            return dict(state=self.state, revision=self.revision, test=self.test, test_index=self.index,
                        tests=TESTS, steps=STEPS, acknowledgements=self.acks, config=self.config,
                        message=self.message, run_id=self.run_id, metrics=self.metrics, history=self.history,
                        sample_count=len(self.samples), elapsed_s=len(self.samples) / 1000,
                        result=self.result, report={k:v for k,v in self.report.items() if k != "runs"} if self.report else None,
                        can_control=self.owner in (None, client) or (self.state not in ("RUNNING", "SAVING") and time.monotonic()-self.last_seen >= 5),
                        stop_status="SIMULATED_RUNNING" if self.state == "RUNNING" else "SIMULATED_STOP_CONFIRMED")
