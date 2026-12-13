"""Supervise one bounded IgH child. Browser requests never carry motor limits."""
import csv
import json
import os
import struct
import subprocess
import threading
import time
import uuid
from pathlib import Path
from datetime import datetime, timezone

from .commissioning import probe_igh
from .runner import Conflict, write_json

ROW = struct.Struct("<10q")
FIELDS = "seq time_ns target_pulse position_pulse velocity_pps status mode error wkc late_ns".split()
NAMES = ["無励磁PDO通信", "無負荷・現在位置保持", "無負荷・相対位置移動"]
ENGINE = Path(__file__).resolve().parent.parent / "build" / "tlc57e"
ERRORS = {10:"停止要求または監視通信断",11:"周期超過",12:"WKCまたはリンク異常",
          13:"ドライブ異常",14:"モード・位置・速度・偏差の範囲外",15:"起動タイムアウト",
          16:"位置範囲外",17:"状態遷移異常",18:"記録遅延",19:"終端で未静止",
          20:"DC同期要求失敗",21:"送信失敗",64:"引数不正",65:"PDO登録失敗",
          66:"マスター取得または識別失敗",67:"PDO/DC/SDO構成失敗",68:"有効化失敗",
          69:"RT優先度またはメモリ固定失敗",70:"停止確認タイムアウト"}


def identity(check):
    device = check["devices"][0]
    return tuple(device.get(key) for key in ("master","position","vendor_id","product_code","revision","serial"))


def settings():
    try:
        p = json.loads(Path(os.environ["MOTORLAB_DEVICE_PROFILE"]).read_text(encoding="utf-8-sig"))
        if p["model"] != "TLC57E" or [int(str(p[k]),0) for k in ("vendor_id","product_code","revision")] != [0xa79,0x3000,1]:
            raise ValueError("LC-EH V1.2のTLC57-E識別値と不一致")
        return p
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise Conflict(f"機器設定を確認してください。{exc}") from exc


def arguments(kind, p):
    if type(kind) is not int or kind not in range(3):
        raise Conflict("試験種別が不正です。")
    if kind == 0:
        return [0,0,2147483647,2147483647,2147483647]
    limits = [p.get(k) for k in ("max_travel_pulses","max_velocity_pps","max_following_pulses")]
    if p.get("allow_enable") is not True or any(type(v) is not int or not 0<v<=2147483647
                                               for v in [*limits,p.get("pulses_per_rev")]):
        raise Conflict("CM4側で換算値・許容範囲・励磁許可を設定してください。")
    delta = p.get("move_pulses") if kind==2 else 0
    if type(delta) is not int or (kind==2 and not delta) or abs(delta)>=limits[0] or 2*abs(delta)>limits[1]:
        raise Conflict("移動量と位置・速度の上限を確認してください。")
    return [kind,delta,*limits]


class Hardware:
    def __init__(self):
        self.kind = 0
        self.passed = -1
        self.rows = []
        self.process = None
        self.message = "無励磁の通信試験から開始してください。"
        self.stop = "未確認"
        self.run_id = None
        self.profile = settings()
        self.cancelled = False
        self.blocked = False

    def info(self):
        problem = ""
        try:
            arguments(self.kind,self.profile)
            if not os.access(ENGINE,os.X_OK):
                problem = "CM4で build/tlc57e をビルドしてください。"
        except Conflict as exc:
            problem = str(exc)
        if self.blocked:
            problem = "停止未確認または保存失敗。現場確認後に工程00からやり直してください。"
        return dict(kind=self.kind, names=NAMES, passed=self.passed, problem=problem,
                    profile={k:self.profile.get(k) for k in ("move_pulses","pulses_per_rev",
                        "max_travel_pulses","max_velocity_pps","max_following_pulses")},
                    message=self.message,stop=self.stop,run_id=self.run_id,
                    count=len(self.rows),last=self.rows[-1] if self.rows else None)

    def start(self,r):
        args = arguments(self.kind,self.profile)
        if self.info()["problem"] or self.kind>self.passed+1:
            raise Conflict("先行試験・設定を確認してください。")
        check = probe_igh()
        if not check["ok"] or identity(check) != identity(r.discovery) or settings()!=self.profile:
            raise Conflict("機器状態または設定が変わりました。工程00で再確認してください。")
        self.run_id = "IGH-"+uuid.uuid4().hex
        self.folder = r.root/self.run_id
        self.folder.mkdir()
        self.rows = []
        self.meta = dict(simulated=False,backend="igh",run_id=self.run_id,profile=self.profile,
                         device=check["devices"][0],test=NAMES[self.kind],status="INCOMPLETE",
                         started_at=datetime.now(timezone.utc).isoformat(),confirmations=r.events.copy())
        write_json(self.folder/"result.json",self.meta)
        self.process = subprocess.Popen([str(ENGINE),"--motorlab-v1",*map(str,args)],
                                        stdin=subprocess.PIPE,stdout=subprocess.PIPE,bufsize=0)
        self.cancelled = False
        self.started = r.last_seen = time.monotonic()
        self.stop = "未確認"
        self.message = "通信確立・計測・停止確認中"
        self.reader = threading.Thread(target=self.read,daemon=True)
        self.reader.start()
        r.state="RUNNING"

    def read(self):
        with self.process.stdout as stream:
            while True:
                data = stream.read(ROW.size)
                if not data or len(data)!=ROW.size or len(self.rows)>=4000:
                    return
                self.rows.append(ROW.unpack(data))

    def request_stop(self):
        self.cancelled = True
        self.message = "停止要求済み・確認中"
        if self.process:
            self.process.stdin.close()

    def tick(self,r):
        proc = self.process
        if proc is None:
            return
        now = time.monotonic()
        if now-r.last_seen>1 or now-self.started>20:
            self.request_stop()
        code = proc.poll()
        if code is None:
            if not self.cancelled:
                try:
                    os.write(proc.stdin.fileno(),b".")
                except OSError:
                    self.request_stop()
            if now-self.started>24:
                proc.kill()
            return
        if self.reader.is_alive():
            return
        proc.stdin.close()
        self.process=None
        self.stop = "PDOで無効・速度ゼロ確認" if code==0 or 10<=code<=21 else "停止未確認"
        self.blocked = self.stop=="停止未確認"
        ok = code==0 and not self.cancelled and len(self.rows)==4000 and all(
            row[0]==i and row[6]==8 and not row[7] and row[8]>0 and
            (not i or row[1]>self.rows[i-1][1]) for i,row in enumerate(self.rows))
        self.message = "計測完了" if ok else ERRORS.get(code,"中断またはデータ不完全")
        self.meta.update(status="MEASURED" if ok else "ABORTED",exit_code=code,
                         stop=self.stop,message=self.message,count=len(self.rows))
        if self.rows:
            positions=[x[3] for x in self.rows]
            self.meta.update(position_p2p=max(positions)-min(positions),
                             max_error=max(abs(x[2]-x[3]) for x in self.rows),
                             max_late_ns=max(x[9] for x in self.rows))
        try:
            with (self.folder/"samples.csv").open("w",newline="") as f:
                writer=csv.writer(f)
                writer.writerow(FIELDS)
                writer.writerows(self.rows)
            write_json(self.folder/"result.json",self.meta)
        except OSError as exc:
            self.blocked=True
            self.message=f"保存失敗 {exc}"
            ok=False
        self.passed=self.kind if ok else min(self.passed,self.kind-1)
        r.state="RESULT" if ok else "ABORTED"
        r.revision=uuid.uuid4().hex
