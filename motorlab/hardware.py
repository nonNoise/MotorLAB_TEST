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
from .diagnose import explain, TRACE_FIELDS
from .coarse import assess
from .characterize import choices,require_scan,build,suggested_conditions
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


def failure_class(code,ok):
    if ok:
        return None
    if code==70:
        return "STOP_UNCONFIRMED"
    if code in (11,18):
        return "CYCLE_OVERRUN"
    if code in (12,20,21,71):
        return "COMMUNICATION_ERROR"
    return {10:"STOP_OR_WATCHDOG",13:"DRIVE_FAULT",14:"GUARD_LIMIT",
            19:"STANDSTILL_ERROR"}.get(code,"INCOMPLETE")


def drive_report(rows,issue,code,expected):
    """Describe observed drive diagnostics independently of the test verdict."""
    fault=warning=last=None
    valid=True
    def observe(sw,err):
        nonlocal fault,warning,last,valid
        if any(type(x) is not int or not 0<=x<=65535 for x in (sw,err)):
            valid=False
            return
        last=(sw,err)
        if sw&8 or err:
            fault=fault or last
        if sw&128:
            warning=warning or last
    for i,row in enumerate(rows):
        if row[0]!=i or row[8]<=0:
            valid=False
            continue
        observe(row[5],row[7])
    if issue and issue.get("valid")==1:
        observe(issue.get("statusword"),issue.get("error_code"))
    if fault or code==13:
        state,label="FAULT","異常検出"
        pair=fault
    elif not valid or not last or code not in (0,14,16,19) or (
            code==0 and len(rows)!=expected) or (code and not (issue and issue.get("valid")==1)):
        state,label="UNKNOWN","判定不能"
        pair=None
    else:
        state,label="NO_FAULT","記録中に異常なし"
        pair=warning or last
    if warning:
        label+="（警告あり）"
    sw,err=pair or (None,None)
    if pair:
        label+=f" ／ 6041h=0x{sw:04X}・603Fh=0x{err:04X}"
    return dict(state=state,label=label,statusword=sw,error_code=err,
                warning=True if warning else None if state=="UNKNOWN" else False)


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


def turn_rise_ms(pulses):
    # Smooth step peak slope = 1.5 * amplitude / rise time.
    # Keep one pulse per cycle where possible within the 60 s buffer.
    return min(29000,max(1000,(3*pulses+1)//2))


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
    # Limiter removed: the move size is not bounded by travel or velocity.
    if type(delta) is not int or (kind==2 and not delta):
        raise Conflict("移動量を確認してください。")
    return [kind,delta,*limits]


# Extra seconds for 01: slave reset before the C engine activates the master.
RESET_ALLOWANCE_S = 60
# Per-run backstop: engine boot + PREOP -> OP. C ends a run itself (exit 15)
# 15 s after activate if it never starts recording.
RUN_ALLOWANCE_S = 45
# AUTO keeps running through short screen dropouts (background tab, sleep,
# WebSocket reconnect). Other modes stop after 1 s.
AUTO_LINK_TIMEOUT_S = 30
# AUTO does not launch the next run while the screen has been silent this long;
# it waits for the screen instead (and gives up at AUTO_LINK_TIMEOUT_S).
AUTO_LINK_WAIT_S = 3


def link_timeout(r):
    a = getattr(r, "automatic", None)
    return AUTO_LINK_TIMEOUT_S if a is not None and a.active else 1

class Hardware:
    def __init__(self, io=None):
        # io: the demo's simulated axis (simulator.Simulator); None for IgH.
        self.io = io
        self.series = None
        self.suggestions={}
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
        self.stop_cause = None
        self.blocked = False
        self.exit_code = None
        self.save_error = ""
        self.base_profile = self.profile.copy()
        # Sessions always start without permission to energize.
        self.hold_candidate = self.profile.get("move_pulses") is None and self.profile.get("allow_enable") is True
        if self.hold_candidate:
            self.profile=dict(model=PROFILE_ID,**IDENTITY,allow_enable=False)
        self.rejection=None
        self.session_hold = False
        self.session_motion = False
        self.turn_result = None
        self.hold_result = None
        self.hold_profile = None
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
        self.session_motion=False
        self.hold_result=None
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
        if self.kind==2 and self.profile.get("turn_rise_ms"):
            return 2000+2*self.profile["turn_rise_ms"]
        return HOLD_COUNTS[self.hold_index] if self.kind==1 else 4000

    @property
    def signal(self):
        return self.series["plans"][self.series["index"]]["signal"]

    def motion_candidate(self):
        h=self.hold_result
        if not h or not self.rest_reference or not self.ref or self.base_profile.get("move_pulses") is not None:
            return None
        resolution=self.scanned.get("resolution",{})
        rev=resolution.get("command_per_rev",{}).get("value")
        enc=resolution.get("encoder_per_rev",{}).get("value")
        if self.base_profile.get("allow_enable") is False and "move_pulses" in self.base_profile:
            return dict(error="ファイル側の励磁許可がありません。移動用プロファイルを確認してください。")
        mask=self.scanned.get("mode_mask")
        if mask is not None and not mask & (1<<(self.model["communication"]["setup"]["mode"]["value"]-1)):
            return dict(error="スキャン結果でCSP対応を確認できません。")
        if not rev or rev!=self.profile["pulses_per_rev"] or not enc or enc<1:
            return None
        noise=max(self.rest_reference["span"],h["span"])
        step=max(noise+1,(rev+enc-1)//enc)
        travel,velocity,following=h["limits"]
        center=h["position"]
        values=dict(move_pulses=step,max_travel_pulses=travel,max_velocity_pps=velocity,
                    max_following_pulses=max(1,min(following,travel-step,step+noise)),
                    min_position_pulses=max(-2147483647,center-travel),
                    max_position_pulses=min(2147483647,center+travel),
                    max_acceleration_pps2=6*step)
        return dict(values=values,center=center,noise=noise,rev=rev,encoder=enc,
                    limits=h["limits"],hold_run=h["run_id"])

    def apply_motion(self,values,device,*,turn=None):
        candidate=self.motion_candidate()
        if not candidate or "error" in candidate or not values or values.get("approved") is not True:
            raise Conflict("今回のスキャン・保持結果と移動範囲の承認が必要です。")
        if "relative_move" not in self.supported:
            raise Conflict("非対応機種です。")
        p={k:values.get(k) for k in candidate["values"]}
        if any(type(n)!=int or abs(n)>2147483647 for n in p.values()):
            raise Conflict("全項目を整数で入力してください。")
        try:
            serial=int(str(device.get("serial")),0)
        except ValueError:
            raise Conflict("機器を再スキャンしてください。") from None
        if not 0<=serial<=0xffffffff:
            raise Conflict("シリアル番号を確認してください。")
        p.update(model=PROFILE_ID,**IDENTITY,pulses_per_rev=candidate["rev"],serial=serial,
                 allow_enable=True,allow_motion=True,allow_characterization=values.get("allow_characterization") is True)
        self.check_scan(p)
        delta=arguments(2,p)[1]
        if turn is not None:
            # The one-turn sequence has a separate scan-bound approval.
            p["turn_rise_ms"]=turn_rise_ms(delta)
        # Limiter removed: no cap, position-range or acceleration rejection.
        if p["min_position_pulses"]>=p["max_position_pulses"]:
            p["min_position_pulses"],p["max_position_pulses"]=-2147483647,2147483647
        if p["max_acceleration_pps2"]<6*abs(delta):
            p["max_acceleration_pps2"]=min(2147483647,6*abs(delta))
        if not self.session_motion:
            self.hold_profile=self.profile.copy()
        self.profile=p
        self.suggestions={}
        self.session_motion=True
        self.session_hold=False
        self.rejection=None
        self.series=None
        self.passed=1
        self.run_id=None
        self.rows=[]
        self.message="今回の移動条件を反映しました。まだ運転していません。"

    def move_signal(self):
        p=self.profile
        rise=p.get("turn_rise_ms",1000)
        return dict(shape=1,pre=1000,duration=2*rise,post=1000,rise=rise,cycles=1,
                    amplitude=p["move_pulses"],rate=0,f0_mhz=0,f1_mhz=0,
                    lower=p["min_position_pulses"],upper=p["max_position_pulses"],
                    accel=p["max_acceleration_pps2"],serial=p["serial"],resolution=p["pulses_per_rev"])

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
            if self.io is None and not path.is_socket():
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
        return dict(kind=self.kind, stop_trace=bool(self.run_id and self.exit_code is not None and getattr(self,"meta",{}).get("first_issue",{}).get("stop_trace")), exit_code=self.exit_code, names=NAMES, suggestions=self.suggestions if self.session_motion and self.passed>=2 else {}, session_motion=self.session_motion,
                    motion_candidate=self.motion_candidate() if self.kind==2 else None,
                    extended_allowed=self.profile.get("allow_characterization") is True, rejection=self.rejection,hold_candidate=self.hold_candidate, experiments=choices(self.model), series=self.series,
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
        # Checked before anything is created: a start cancelled here never ran,
        # so it must not mark the axis as stop-unconfirmed (blocked).
        if getattr(r,"automatic",None) and time.monotonic()-r.last_seen>link_timeout(r):
            raise Conflict("操作画面の応答がないため開始を取り消しました。")
        check = self.io.probe() if self.io else probe_igh()
        if self.ref and self.ref["template_sha256"]!=fingerprint(self.model):
            raise Conflict("機種モデルが変わりました。再起動して再確認してください。")
        if not check["ok"] or identity(check) != identity(r.discovery) or settings()!=self.base_profile:
            raise Conflict("機器状態または設定が変わりました。工程00で再確認してください。")
        if self.kind and getattr(r,"automatic",None):
            from .inventory import read_details
            initial=r.discovery["inventory"][0]["details"]["sdo_objects"]
            required={k for k,v in initial.items() if v.get("target") in (
                "resolution.command_per_rev","resolution.encoder_per_rev","drive_parameters.loop_mode")
                or (v.get("target","").startswith("configured_limits.") and v.get("raw_number") is not None)}
            required.update(k for k in ("6080:00","607F:00")
                            if initial.get(k,{}).get("raw_number") is not None)
            if r.automatic.plan.get("sweep"):
                # Compare raw settings for drift without assuming their units.
                required.update(k for k in ("607D:01","607D:02",
                                             "60C5:00","60C6:00","6065:00")
                                if initial.get(k,{}).get("raw_number") is not None)
            required.add("6502:00")
            fresh=read_details(check["executable"],check["devices"][0],self.model,time.monotonic()+.75,required)
            current=fresh["communication"]["sdo_objects"]
            for k in sorted(required):
                actual=current[k].get("raw_number")
                expected=initial[k].get("raw_number")
                if actual is None or actual!=expected:
                    raise Conflict(f"再読取に失敗または変更を検出。SDO {k}={actual} ／ 条件 00の読取値 {expected} と一致。再スキャンしてください。")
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
                         simulated=self.io is not None,backend="demo" if self.io else "igh",run_id=self.run_id,profile=self.profile,
                         device=check["devices"][0],test=NAMES[self.kind],target_count=self.target_count,status="INCOMPLETE",
                         started_at=datetime.now(timezone.utc).isoformat(),confirmations=r.events.copy())
        if getattr(getattr(r,"automatic",None),"probing",False):
            self.meta.update(test="02B 粗チェック",probe=True)
        if self.turn_result:
            self.meta["hand_turn"]=self.turn_result
        if self.session_motion:
            self.meta.update(session_motion=True,motion_candidate=self.motion_candidate(),
                             signal=self.signal if self.series else self.move_signal())
        if self.session_motion and self.meta["signal"]["shape"]!=0 and "feedback_peak_pps" in self.profile:
            peak=self.profile["feedback_peak_pps"]
            self.meta["effective_limits"].update(command_velocity_pps=args[3],max_velocity_pps=peak)
        if self.series:
            self.meta.update(test=self.series["recipe"],series=self.series)
        write_json(self.folder/"result.json",self.meta)
        try:
            options = {"hold_profile": self.profile} if session_hold else {}
            if self.session_motion:
                options.update(motion_profile=self.profile,signal_plan=self.meta["signal"],extended=bool(self.series or self.profile.get("turn_rise_ms")))
            elif self.series:
                options["signal_plan"]=self.signal
            if getattr(r,"automatic",None):
                options["automatic"]=True
            self.process = (self.io.engine if self.io else Engine)(r.session_id,self.run_id,args,**options)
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
        self.stop_cause = None
        self.started = r.last_seen = time.monotonic()
        self.stop = "未確認"
        self.message = "通信確立・計測・停止確認中"
        self.reader = threading.Thread(target=self.process.read,args=(self.rows,),daemon=True)
        self.reader.start()
        r.state="RUNNING"

    def request_stop(self, cause="停止要求"):
        if not self.cancelled:
            self.stop_cause = cause
        self.cancelled = True
        self.message = "停止要求済み・確認中"
        if self.process:
            self.process.stop()

    def tick(self,r):
        proc = self.process
        if proc is None:
            return
        now = time.monotonic()
        # 01 first resets the slave's EtherCAT state (INIT -> PREOP, AL code
        # reads; up to ~25 s), then the master takes it PREOP -> SAFEOP -> OP.
        # C itself ends 01 with exit 15 if OP is not reached 15 s after
        # activate, so this is only a backstop and must not cut that short.
        budget=RUN_ALLOWANCE_S+(self.target_count/1000 if self.series or self.profile.get("turn_rise_ms") else 0)+(RESET_ALLOWANCE_S if self.kind==0 else 0)
        gap=now-r.last_seen
        if gap>link_timeout(r):
            self.request_stop(f"画面との通信断 {gap:.1f} 秒（上限 {link_timeout(r)} 秒）")
        elif now-self.started>budget:
            self.request_stop(f"走行の時間枠 {budget:.0f} 秒を超過")
        if self.exit_code is None:
            self.exit_code = proc.poll()
        if self.exit_code is None or self.reader.is_alive():
            return
        code = self.exit_code
        if proc.invalid:
            code = self.exit_code = 71
        self.process=None
        if code==0 or 10<=code<=21:
            self.stop = ("PDOで運転許可OFF・速度ゼロ確認（電源遮断は未確認）" if self.series or self.session_motion or self.kind in (0,1)
                         else "PDOで無効・速度ゼロ確認")
        else:
            self.stop = "停止未確認"
        self.blocked = self.stop=="停止未確認"
        pre=self.signal["pre"] if self.series else 1000
        ok = code==0 and not self.cancelled and len(self.rows)==self.target_count and all(
            row[0]==i and row[6]==self.model["communication"]["setup"]["mode"]["value"] and not row[7] and row[8]>0 and
            (self.kind!=0 or (row[4]==0 and (row[5]&0x4f==0x40 or row[5]&0x6f==0x21))) and
            (self.kind!=1 or ((row[5]&0x6f)==0x27 and row[2]==self.rows[0][2])) and
            (not (self.series or self.session_motion) or (row[5]&0x6f)==0x27 or (i<pre and (row[5]&0x6f)==0x23)) and
            (not i or row[1]>self.rows[i-1][1]) for i,row in enumerate(self.rows))
        self.message = "計測完了" if ok else ERRORS.get(code,"中断またはデータ不完全")
        issue=getattr(proc,"first_issue",None)
        if not ok and isinstance(issue,dict) and all(type(issue.get(k)) is int for k in
                ("reason","statusword","error_code","samples","valid")):
            self.meta["first_issue"]=issue
            reason=issue["reason"]
            sw=issue["statusword"]
            detail=f"初発 reason={reason} {ERRORS.get(reason,'異常')} ／ 記録 {issue['samples']} 点"
            if reason==14:
                detail+=" ／ "+explain(issue,self.meta.get("effective_limits"))
            if issue["valid"]:
                detail+=f" ／ SW=0x{sw:04X}・603F=0x{issue['error_code']:04X}"
                if reason==14 and not issue.get("output_check") and self.kind and type(issue.get("speed")) is int:
                    rev=self.profile["pulses_per_rev"]
                    limit=issue.get("velocity_limit",self.meta["effective_limits"]["max_velocity_pps"])
                    if abs(issue["speed"])>limit:
                        detail+=f" ／ 606Ch瞬時値 {issue['speed']*60/rev:.5g} rpm（上限 {limit*60/rev:.5g} rpm）。設備の許容値と速度波形を確認してください。"
                if sw&8:
                    detail+=" ／ 6041 bit3 Fault。ドライブ本体のアラーム表示・履歴を確認してください。"
            self.message=detail+f" ／ exit={code}"+(" "+self.message if reason!=code else "")
        self.meta["drive_status"]=drive_report(self.rows,self.meta.get("first_issue"),code,self.target_count)
        if self.meta.get("probe"):
            self.meta["coarse"]=dict(assess(self.rows,self.meta["signal"],
                self.scanned["resolution"]["encoder_per_rev"]["value"],
                self.meta["motion_candidate"]["noise"],issue,ok),run_id=self.run_id)
        self.meta.update(failure_class=failure_class(code,ok),status="MEASURED" if ok else "ABORTED",exit_code=code,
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
            trace=self.meta.get("first_issue",{}).get("stop_trace")
            if trace:
                self.meta["first_issue"]["stop_trace_fields"]=TRACE_FIELDS
                with (self.folder/"stop_trace.csv").open("w",newline="") as f:
                    writer=csv.writer(f)
                    writer.writerow(TRACE_FIELDS)
                    writer.writerows(trace)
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
        if self.kind==1:
            self.hold_result=(dict(position=self.rows[-1][3],span=self.summary["span"],limits=self.current_limits(),
                                   run_id=self.run_id) if ok else None)
        if self.kind==1 and self.hold_index<len(HOLD_COUNTS)-1:
            self.passed=0
        else:
            self.passed=self.kind if ok else min(self.passed,self.kind-1)
        if ok and self.session_motion and not self.meta.get("probe") and not self.series and not self.experiment_problem():
            self.suggestions=suggested_conditions(self)
        r.state="RESULT" if ok else "ABORTED"
        r.revision=uuid.uuid4().hex
