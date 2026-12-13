import uuid

from .commissioning import probe_demo, probe_igh, igh_availability
from .runner import DemoRunner, Conflict


class WorkbenchRunner(DemoRunner):
    def __init__(self, root):
        self.backend = "demo"
        self.setup_complete = False
        self.discovery = None
        super().__init__(root)

    def action(self, client, action, payload):
        with self.lock:
            self.own(client)
            if payload.get("revision") != self.revision:
                raise Conflict("画面を更新してから操作してください。")
            if action in ("backend", "setup_reset"):
                if self.state in ("RUNNING", "SAVING", "SAVE_FAILED"):
                    raise Conflict("停止と保存の完了後に切り替えてください。")
                backend = payload.get("backend") if action == "backend" else self.backend
                if backend not in ("demo", "igh"):
                    raise Conflict("デモまたはIgHを選択してください。")
                if backend == "igh" and not igh_availability()["available"]:
                    raise Conflict("この環境ではIgHを利用できません。デモを選択してください。")
                self.backend = backend
                self.setup_complete = False
                self.discovery = None
                self.index = 0
                self.history = []
                self.report = None
                self.session_id = "SESSION-" + uuid.uuid4().hex
                self._prepare()
            elif action in ("discover", "setup_confirm"):
                if self.setup_complete:
                    raise Conflict("工程00に戻ってから確認してください。")
                # Re-read at OK: an old successful scan cannot authorize progression.
                self.discovery = probe_demo() if self.backend == "demo" else probe_igh()
                self.revision = uuid.uuid4().hex
                if action == "setup_confirm" and self.discovery["ok"]:
                    self.setup_complete = True
                self.last_seen = __import__("time").monotonic()
            else:
                if not self.setup_complete:
                    raise Conflict("工程00の機器確認と確認完了・OKが必要です。")
                if self.backend == "igh":
                    raise Conflict("IgHの機器確認まで実装済みです。実機周期制御エンジンの接続・検証が完了するまで計測できません。")
                result = super().action(client, action, payload)
                if action != "restart":
                    return result
                self.setup_complete = False
                self.discovery = None
            return self.snapshot(client)

    def snapshot(self, client):
        with self.lock:
            result = super().snapshot(client)
            result.update(backend=self.backend, setup_complete=self.setup_complete,
                          discovery=self.discovery, motion_available=self.backend == "demo",
                          igh=igh_availability())
            if not self.setup_complete:
                result.update(state="COMMISSIONING", message="工程00：セットアップと機器確認を完了してください。")
            elif self.backend == "igh":
                result.update(state="HARDWARE_PENDING", stop_status="UNKNOWN",
                              message="01：機器接続確認済み。実機周期制御エンジン未接続のため試験開始はロックされています。")
            return result
