"""Client of the standalone MotorLab C engine. Session settings never modify the on-disk profile."""
import csv
from .ipc import Engine, endpoint, StartRejected
import threading
import time
import uuid
from datetime import datetime, timezone

from .commissioning import probe_igh, load_profile, IDENTITY, MODEL, PROFILE_ID, COMMAND_MIN, COMMAND_MAX
from .models import fingerprint, supported_tests
from .identification import archive
from .characterize import choices,require_scan,build
from .runner import Conflict, write_json

FIELDS = "seq time_ns target_pulse position_pulse velocity_pps status mode error wkc late_ns".split()
LIMIT_KEYS = ("max_travel_pulses", "max_velocity_pps", "max_following_pulses")
HOLD_COUNTS = (500, 1000, 2000, 4000)
NAMES = ["PDO通信（励磁指令なし）", "無負荷・現在位置保持", "無負荷・相対位置移動"]
ERRORS = {10:"停止要求または監視通信断",11:"周期超過",12:"WKCまたはリンク異常",
          13:"ドライブ異常",14:"モード・位置・速度・偏差の範囲外",15:"起動タイムアウト",
          16:"位置範囲外",17:"状態遷移異常",18:"記録遅延",19:"静止条件不成立または終端偏差超過",
          20:"DC同期要求失敗",21:"送信失敗",64:"引数不正",65:"PDO登録失敗",
          66:"マスター取得または識別失敗",67:"PDO/DC/SDO構成失敗",68:"有効化失敗",
          69:"RT優先度またはメモリ固定失敗",70:"停止確認タイムアウト",71:"Cエンジンとの通信断・停止未確認",
          72:"SCHED_FIFO 優先度50の設定失敗。C端末で sh scripts/start-igh.sh のRT CHECKを確認してください。",
          73:"mlockall メモリ固定失敗。C端末でMEMLOCK上限を確認してください。"}


def identity(check):
    device = check["devices"][0]
    return tuple(device.get(key) for key in ("master","position","vendor_id","product_code","revision","serial"))


def settings():
    try:
        p = load_profile()
        if p["model"] != PROFILE_ID or [int(str(p[k]),0) for k in ("vendor_id","product_code","revision")] != list(IDENTITY.values()):
            raise ValueError("使用中のモデル識別値と不一致")
        return p
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise Conflict(f"機器設定を確認してください。{exc}") from exc


def arguments(kind, p):
    if type(kind) is not int or kind not in range(3):
        raise Conflict("試験種別が不正です。")
    if kind == 0:
        return [0,0,2147483647,2147483647,2147483647]
    names = LIMIT_KEYS
    invalid = [key for key in ("pulses_per_rev", *names)
               if type(p.get(key)) is not int or not 0 < p[key] <= 2147483647]
    problems = []
    if not invalid and not COMMAND_MIN<=p["pulses_per_rev"]<=COMMAND_MAX:
        invalid.append("pulses_per_rev")
    if invalid:
        problems.append("未設定または正の整数が必要な項目 " + "、".join(invalid))
    if p.get("allow_enable") is not True:
        problems.append("励磁許可なし（allow_enable）。実機の条件確認が必要です。")
    if problems:
        raise Conflict(" ／ ".join(problems))
    limits = [p[key] for key in names]
    delta = p.get("move_pulses") if kind==2 else 0
    if type(delta) is not int or (kind==2 and not delta) or abs(delta)>=limits[0] or 2*abs(delta)>limits[1]:
        raise Conflict("移動量と位置・速度の上限を確認してください。")
    return [kind,delta,*limits]


class Hardware:
    def __init__(self):
        self.series = None
        self.model = MODEL
        self.supported = supported_tests(self.model)
        self.ref = None
        self.scanned = {}
        self.analysis = None
        self.kind = 0
        self.passed = -1
        self.hold_index = 0
        self.summary = None
        self.rows = []
        self.process = None
        self.message = "PDO通信試験から開始してください。"
        self.stop = "未確認"
        self.run_id = None
        self.profile = settings()
        self.cancelled = False
        self.blocked = False
        self.exit_code = None
        self.save_error = ""
        self.base_profile = self.profile.copy()
        # Old browser-generated hold-only files are suggestions, never a fresh approval.
        self.hold_candidate = self.profile.get("move_pulses") is None and self.profile.get("allow_enable") is True
        if self.hold_candidate:
            self.profile["allow_enable"]=False
        self.rejection=None
        self.session_hold = False
        self.rest_reference = None

    def hold_setup(self):
        return dict(hold_candidate=self.hold_candidate,scanned=self.scanned,command_bounds=[COMMAND_MIN,COMMAND_MAX],profile={k:self.profile.get(k) for k in ("pulses_per_rev",*LIMIT_KEYS)},
                    staged=self.profile.get("staged_hold_limits") is True,
                    enabled=self.profile.get("allow_enable") is True,session_hold=self.session_hold)

    def current_limits(self):
        limits = arguments(self.kind,self.profile)[2:]
        if self.kind==1 and self.profile.get("staged_hold_limits") is True:
            return [max(1,n*self.target_count//4000) for n in limits]
        return limits

    def check_scan(self, profile):
        mode=self.scanned.get("drive_parameters",{}).get("loop_mode",{}).get("value")
        rev=self.scanned.get("resolution",{}).get("command_per_rev",{}).get("value")
        if mode is not None and mode!=2:
            raise Conflict("工程00の読取値が閉ループではありません。実機を確認して再スキャンしてください。")
        if rev is not None and rev!=profile.get("pulses_per_rev"):
            raise Conflict("指令分解能が工程00の読取値と一致しません。pulses_per_rev を確認してください。")

    def apply_hold(self, values):
        if (not values or values.get("fixture_checked") is not True or
                values.get("limits_checked") is not True or values.get("pa002") != 2):
            raise Conflict("固定・停止手段、閉ループ設定と監視上限を確認してください。")
        fields = ("pulses_per_rev","max_travel_pulses","max_velocity_pps","max_following_pulses")
        profile = dict(model=PROFILE_ID, **IDENTITY, allow_enable=True, move_pulses=None,
                       staged_hold_limits=values.get("staged_hold_limits") is True,
                       **{key:values.get(key) for key in fields})
        arguments(1, profile)
        self.check_scan(profile)
        if not COMMAND_MIN <= profile["pulses_per_rev"] <= COMMAND_MAX:
            raise Conflict("PA_003の実機設定を確認してください。")
        self.profile = profile
        self.session_hold = True
        self.hold_candidate=False
        self.rejection=None
        self.hold_index = 0
        self.passed = min(self.passed,0)
        self.message = "今回の工程02に設定を反映しました。励磁は開始していません。"

    @property
    def target_count(self):
        if self.series:
            return sum(self.signal[k] for k in ("pre","duration","post"))
        return HOLD_COUNTS[self.hold_index] if self.kind==1 else 4000

    @property
    def signal(self):
        return self.series["plans"][self.series["index"]]["signal"]

    def experiment_problem(self):
        if self.passed<2:
            return "工程03まで完了してください。"
        try:
            require_scan(self)
            arguments(2,self.profile)
        except Conflict as exc:
            return str(exc)
        return ""

    def prepare_experiment(self,config,device):
        problem=self.experiment_problem()
        if problem:
            raise Conflict(problem)
        try:
            serial=int(str(device.get("serial")),0)
        except ValueError:
            raise Conflict("シリアル番号を取得できません。工程00で再確認してください。") from None
        self.series=build(self,config,serial)
        self.kind=2
        self.run_id=None
        self.rows=[]
        self.message="信号と上限を確認してください。"

    def info(self):
        problem = ""
        path = endpoint()
        limits = None
        try:
            if ("communication","hold","relative_move")[self.kind] not in self.supported:
                raise Conflict("この機種では非対応の試験です。")
            if self.series and self.experiment_problem():
                raise Conflict(self.experiment_problem())
            limits = self.current_limits()
            if self.kind:
                self.check_scan(self.profile)
            if not path.is_socket():
                problem = "Cのソケットが見つかりません。Pythonと同じユーザーで ./build/motorlabd を起動し、両端末のパスを確認してください。"
        except OSError as exc:
            problem = f"Cのソケットを確認できません。ユーザーとアクセス権を確認してください。{exc}"
        except Conflict as exc:
            problem = str(exc)
        if self.blocked:
            label = f"exit={self.exit_code}" if self.exit_code is not None else "接続・開始失敗"
            problem = f"{label} ／ {self.message} ／ {self.stop}"
            if self.save_error:
                problem += f" ／ 保存失敗 {self.save_error}"
            problem += "。現場で停止を確認し、原因を解消してから工程00へ戻ってください。"
        return dict(kind=self.kind, names=NAMES, rejection=self.rejection,hold_candidate=self.hold_candidate, experiments=choices(self.model), series=self.series,
                    experiment_problem=self.experiment_problem(),
                    envelope={k:self.profile.get(k) for k in ("min_position_pulses","max_position_pulses","max_acceleration_pps2")},
                     scanned=self.scanned, analysis=self.analysis, command_bounds=[COMMAND_MIN,COMMAND_MAX],model_ref=self.ref, rest_reference=self.rest_reference if self.kind==1 else None, effective_limits=limits,
                    staged=self.profile.get("staged_hold_limits") is True, target_count=self.target_count,
                    summary=self.summary if self.run_id else None, hold_counts=HOLD_COUNTS, hold_index=self.hold_index, passed=self.passed, problem=problem, session_hold=self.session_hold, socket_path=str(path), blocked=self.blocked, save_error=self.save_error,
                    profile={k:self.profile.get(k) for k in ("move_pulses","pulses_per_rev",
                        "max_travel_pulses","max_velocity_pps","max_following_pulses")},
                    message=self.message,stop=self.stop,run_id=self.run_id,
                    count=len(self.rows),last=self.rows[-1] if self.rows else None)

    def start(self,r):
        args = arguments(self.kind,self.profile)
        if self.kind==1:
            args[2:]=self.current_limits()
            args.append(self.target_count)
        if self.info()["problem"] or self.kind>self.passed+1:
            raise Conflict("先行試験・設定を確認してください。")
        check = probe_igh()
        if self.ref and self.ref["template_sha256"]!=fingerprint(self.model):
            raise Conflict("機種モデルが変わりました。再起動して再確認してください。")
        if not check["ok"] or identity(check) != identity(r.discovery) or settings()!=self.base_profile:
            raise Conflict("機器状態または設定が変わりました。工程00で再確認してください。")
        self.analysis = None
        self.exit_code = None
        self.rejection=None
        self.run_id = "IGH-"+uuid.uuid4().hex
        self.summary = None
        self.folder = r.root/self.run_id
        self.folder.mkdir()
        self.rows = []
        session_hold = self.session_hold and self.kind==1
        self.meta = dict(model_key=self.model["key"],model_sha256=fingerprint(self.model),model_ref=self.ref,
                         session_hold=session_hold,effective_limits=dict(zip(LIMIT_KEYS,args[2:5])) if self.kind else None,
                         simulated=False,backend="igh",run_id=self.run_id,profile=self.profile,
                         device=check["devices"][0],test=NAMES[self.kind],target_count=self.target_count,status="INCOMPLETE",
                         started_at=datetime.now(timezone.utc).isoformat(),confirmations=r.events.copy())
        if self.series:
            self.meta.update(test=self.series["recipe"],series=self.series)
        write_json(self.folder/"result.json",self.meta)
        try:
            options = {"hold_profile": self.profile} if session_hold else {}
            if self.series:
                options["signal_plan"]=self.signal
            self.process = Engine(r.session_id,self.run_id,args,**options)
        except Conflict as exc:
            rejected=isinstance(exc,StartRejected)
            self.blocked=not rejected
            self.stop="試験未開始" if rejected else "停止未確認"
            self.message=str(exc)
            if rejected:
                self.rejection=self.message
                self.meta["rejection_code"]=exc.code
            self.meta.update(status="REJECTED" if rejected else "ABORTED",
                             stop=self.stop,message=self.message,count=0)
            try:
                write_json(self.folder/"result.json",self.meta)
            except OSError as save_exc:
                self.blocked=True
                self.save_error = str(save_exc)
            raise
        self.cancelled = False
        self.started = r.last_seen = time.monotonic()
        self.stop = "未確認"
        self.message = "通信確立・計測・停止確認中"
        self.reader = threading.Thread(target=self.process.read,args=(self.rows,),daemon=True)
        self.reader.start()
        r.state="RUNNING"

    def request_stop(self):
        self.cancelled = True
        self.message = "停止要求済み・確認中"
        if self.process:
            self.process.stop()

    def tick(self,r):
        proc = self.process
        if proc is None:
            return
        now = time.monotonic()
        if now-r.last_seen>1 or now-self.started>20+(self.target_count/1000 if self.series else 0):
            self.request_stop()
        if self.exit_code is None:
            self.exit_code = proc.poll()
        if self.exit_code is None or self.reader.is_alive():
            return
        code = self.exit_code
        if proc.invalid:
            code = self.exit_code = 71
        self.process=None
        if code==0 or 10<=code<=21:
            self.stop = ("PDOで運転許可OFF・速度ゼロ確認（電源遮断は未確認）" if self.series or self.kind in (0,1)
                         else "PDOで無効・速度ゼロ確認")
        else:
            self.stop = "停止未確認"
        self.blocked = self.stop=="停止未確認"
        ok = code==0 and not self.cancelled and len(self.rows)==self.target_count and all(
            row[0]==i and row[6]==self.model["communication"]["setup"]["mode"]["value"] and not row[7] and row[8]>0 and
            (self.kind!=0 or (row[4]==0 and (row[5]&0x4f==0x40 or row[5]&0x6f==0x21))) and
            (self.kind!=1 or ((row[5]&0x6f)==0x27 and row[2]==self.rows[0][2])) and
            (not self.series or (row[5]&0x6f)==0x27 or (i<self.signal["pre"] and (row[5]&0x6f)==0x23)) and
            (not i or row[1]>self.rows[i-1][1]) for i,row in enumerate(self.rows))
        self.message = "計測完了" if ok else ERRORS.get(code,"中断またはデータ不完全")
        self.meta.update(status="MEASURED" if ok else "ABORTED",exit_code=code,
                         stop=self.stop,message=self.message,count=len(self.rows))
        if self.rows:
            positions=[x[3] for x in self.rows]
            self.meta.update(position_p2p=max(positions)-min(positions),
                             max_error=max(abs(x[2]-x[3]) for x in self.rows),
                             max_late_ns=max(x[9] for x in self.rows))
            self.summary=dict(span=self.meta["position_p2p"],error=self.meta["max_error"],
                              speed=max(abs(x[4]) for x in self.rows))
        try:
            with (self.folder/"samples.csv").open("w",newline="") as f:
                writer=csv.writer(f)
                writer.writerow(FIELDS)
                writer.writerows(self.rows)
            archive(r.root,self.folder,self.model,self.ref,self.meta,self.rows,self.kind,self.series)
            self.analysis=self.meta["analysis"]
            write_json(self.folder/"result.json",self.meta)
        except (OSError,ValueError,KeyError,TypeError) as exc:
            self.blocked=True
            self.save_error=str(exc)
            ok=False
        if self.kind==0:
            self.rest_reference = None
            if ok:
                start = self.rows[0][3]
                self.rest_reference = dict(start=start, travel=max(abs(row[3]-start) for row in self.rows),
                                           span=self.summary["span"], speed=self.summary["speed"])
        if self.kind==1 and self.hold_index<len(HOLD_COUNTS)-1:
            self.passed=0
        else:
            self.passed=self.kind if ok else min(self.passed,self.kind-1)
        r.state="RESULT" if ok else "ABORTED"
        r.revision=uuid.uuid4().hex
