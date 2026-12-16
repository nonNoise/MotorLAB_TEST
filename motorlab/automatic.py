"""One approval per scan. Failed runs are never restarted."""
import json
from decimal import Decimal
import time
import uuid
from datetime import datetime, timezone
from .characterize import choices, SHAPES, suggested_conditions
from .hardware import COMMAND_MIN, COMMAND_MAX, LIMIT_KEYS, identity, turn_rise_ms
from .runner import Conflict, write_json
from .adaptive import Adaptive, SPEED_STAGES, speed_rates, sweep_offer, procedure
from .fixtures import check_limits, registry
from .models import asset_folder
from . import batch_report, handturn
from .commissioning import probe_igh


def motor_velocity(scan,ref,rev):
    """Read only a model-mapped maximum from this scan, never a speed sample."""
    objects=ref.get("details",{}).get("sdo_objects",{})
    info=dict(pps=None,sdo=None,raw_6080=objects.get("6080:00",{}).get("raw_number"),
              raw_607f=objects.get("607F:00",{}).get("raw_number"))
    entry=scan.get("configured_limits",{}).get("max_velocity",{})
    address=entry.get("sdo")
    obj=objects.get(address,{})
    if (not rev or not address or address.upper() in ("606C:00","6081:00","607F:00","60FF:00") or
            entry.get("source")!="scanned" or obj.get("source")!="scanned" or
            obj.get("target")!="configured_limits.max_velocity" or
            obj.get("raw_number")!=entry.get("value") or type(entry.get("value")) is not int or
            obj.get("unit")!=entry.get("unit") or entry.get("unit") not in ("pulse/s","rpm")):
        return info
    value=entry["value"]
    info.update(sdo=address,value=value,unit=entry["unit"],
                pps=value if entry["unit"]=="pulse/s" else value*rev//60)
    return info


def offer(hw, report, fixture=None, feedback_rpm='', explore=False, *, characterize=False, one_rev=False):
    refs=report.get("inventory",[])
    if len(refs)!=1 or not refs[0]["known"] or "communication" not in refs[0]["tests"]:
        return None
    ref=refs[0]
    plan=dict(token=uuid.uuid4().hex,characterize=characterize,scan=ref["scan"],motion=None,fixture=fixture,feedback_rpm=feedback_rpm,explore=explore)
    plan["one_rev"]=bool(characterize and one_rev)
    plan["procedure"]=procedure()
    scan=hw.scanned
    res=scan.get("resolution",{})
    rev=res.get("command_per_rev",{}).get("value")
    enc=res.get("encoder_per_rev",{}).get("value")
    plan["motor_velocity"]=motor_velocity(scan,ref,rev)
    motor_cap=plan["motor_velocity"]["pps"]
    center=scan.get("position_pulse")
    loop=scan.get("drive_parameters",{}).get("loop_mode",{}).get("value")
    mode=hw.model["communication"]["setup"]["mode"]["value"]
    missing=[]
    if not rev or not COMMAND_MIN<=rev<=COMMAND_MAX:
        missing.append("指令分解能")
    if not enc or enc<1:
        missing.append("エンコーダ分解能")
    if loop!=2:
        missing.append("閉ループ確認")
    if scan.get("mode_mask") is None or not scan["mode_mask"]&(1<<(mode-1)):
        missing.append("CSP対応")
    if center is None:
        missing.append("現在位置 6064")
    try:
        if not 0<=int(str(report["devices"][0].get("serial")),0)<=0xffffffff:
            raise ValueError
    except ValueError:
        missing.append("シリアル")
    if not {"hold","relative_move"}.issubset(ref["tests"]):
        missing.append("保持・移動対応")
    if missing:
        return dict(plan,reason="未確認項目　"+"、".join(missing),
                    guidance=(f"scan: command_per_rev={rev} [{COMMAND_MIN}..{COMMAND_MAX}], "
                             f"encoder_per_rev={enc} (>0), loop_mode={loop} (=2), "
                             f"mode_mask={scan.get('mode_mask')} (bit {mode-1}), position_pulse={center} (必須)").replace("None","null"))
    if hw.base_profile.get("move_pulses") is not None or (
            "move_pulses" in hw.base_profile and not hw.hold_candidate):
        return dict(plan,reason="外部プロファイルを優先。移動は個別試験を使用してください。")
    # Two rounded feedback increments for the coarse position check.
    # This is a proposed command, not a drive or fixture rating.
    q=(rev+enc-1)//enc
    a=2*q
    # AUTO reserves a quantization increment on each side of the comparison.
    # Do not change the displacement threshold used to detect motion.
    following=q
    if characterize:
        caps={"AUTO":2*q}
        if fixture:
            caps["治具"]=fixture["max_following_pulses"]
        entry=scan.get("configured_limits",{}).get("following_error",{})
        if entry.get("source")=="scanned" and entry.get("unit")=="pulse" and entry.get("value") is not None:
            caps["実機SDO"]=entry["value"]
        if hw.hold_candidate:
            caps["保持設定"]=hw.base_profile.get("max_following_pulses")
        if any(type(v)!=int or v<q for v in caps.values()):
            return dict(plan,reason=f"追従偏差上限 {caps} pulse ／ 必要値 ≥ {q} pulse")
        following=min(caps.values())
        plan["following_caps"]=caps
    # Stable speed needs three windows of ten counts each at 10% tolerance.
    travel=36*q+1
    sweep=None
    registered=fixture.get("speed_sweep") if explore and fixture else None
    sweep_travel=travel
    sweep_accel=6*a
    if registered:
        if hw.hold_candidate:
            return dict(plan,reason="外部保持プロファイル併用時は治具の拡張昇速を実施できません。")
        sweep_travel=registered["max_travel_pulses"]
        sweep_accel=registered["max_acceleration_pps2"]
    # Device settings bound the proposal. Equipment approval is independent
    # and mandatory before the C engine receives a separate feedback ceiling.
    peak=None
    if feedback_rpm:
        peak=int(Decimal(feedback_rpm)*rev/60)
    elif fixture:
        # A registered equipment ceiling still needs a separate approval at 00.
        # It does not request an extended command sweep.
        peak=int((registered or fixture)["max_velocity_pps"])
        if hw.hold_candidate and type(hw.base_profile.get("max_velocity_pps")) is int:
            peak=min(peak,hw.base_profile["max_velocity_pps"])
    if characterize and peak is None:
        return dict(plan,reason="設備の瞬時速度上限が未確認です。",
                    guidance="feedback_peak_pps=null ／ 取得元=登録治具または現場承認 ／ 正の許容値が必要です。モーターの最大性能は未取得でも計測できます。")
    if motor_cap is not None:
        if motor_cap<2*a:
            return dict(plan,reason=f"実機の最大速度設定が微小試験の指令上限を下回ります。scanned max_velocity={motor_cap} pulse/s 条件 ≥ {2*a}")
        candidates=[motor_cap]
        if peak is not None:
            candidates.append(peak)
        if fixture:
            candidates.append(int(fixture["max_velocity_pps"]))
        if hw.hold_candidate and type(hw.base_profile.get("max_velocity_pps")) is int:
            candidates.append(hw.base_profile["max_velocity_pps"])
        peak=min(candidates)
        plan["motor_velocity"]["applied"]=peak==motor_cap
    extended=bool(explore and (fixture or feedback_rpm))
    if extended:
        if not any(c["key"]=="speed" and c["supported"] for c in choices(hw.model)):
            return dict(plan,reason="速度探索に非対応です。")
        if registered and peak>registered["max_velocity_pps"]:
            return dict(plan,reason="治具の昇速試験用速度上限を超えます。")
        sweep=sweep_offer(rev,enc,peak,sweep_travel,sweep_accel)
        if sweep:
            sweep.update(travel=sweep_travel,accel=sweep_accel,registered=bool(registered))
        elif not characterize:
            return dict(plan,reason="通常の指令上限を超える探索余地がありません。上限探索を解除して再スキャンしてください。")
    # Reserve cumulative displacement for each non-returning trajectory.
    budget=travel+a+4*travel+7*q*4+2*q  # 02B command plus tracking margin
    if characterize:
        budget+=a+q+3*(following-q)  # both probes and 03
        plan["probe_steps"]=list(dict.fromkeys((a,q,q+(q+1)//2)))
        if len(plan["probe_steps"])>2:
            budget+=plan["probe_steps"][2]+following
    for c in choices(hw.model):
        if c["key"]=="speed" and c["supported"]:
            # Reserve both runs at each stage before presenting the approval.
            budget+=2*(sweep["stages"] if sweep else SPEED_STAGES)*sweep_travel
        elif c["shape"]=="Ramp":
            budget+=7*q*(len(plan["procedure"]["acceleration_rise_divisors"]) if c["key"]=="accel" else 2 if c["sweep"] else 1)
        if c["shape"]=="Step":
            budget+=a*(3 if c["sweep"] else 1)
    turn=None
    if plan["one_rev"]:
        # Only the position probes use the expanded range. Hold, 03 and
        # the velocity tests retain their own envelopes.
        if rev<=a or hw.hold_candidate or rev*6>2147483647:
            return dict(plan,reason=f"1回転探索不可。scan rev={rev}、微小指令={a}、外部保持設定={hw.hold_candidate}")
        prefix=[]
        amplitude=rev
        while amplitude>a:
            prefix.append(amplitude)
            amplitude//=2
        budget+=sum(x+following for x in prefix)
        turn=dict(max_travel_pulses=rev+following,max_velocity_pps=2*rev,
                  max_acceleration_pps2=6*rev,max_following_pulses=following)
        if peak<turn["max_velocity_pps"]:
            return dict(plan,reason=f"1回転探索の速度条件不足。設備・実機制約後 {peak} pulse/s < 必要指令枠 {2*rev} pulse/s",
                        guidance="設備の許容値を変更せず、1回転探索を解除して再スキャンできます。")
        # Limit the planned smooth-step slope to one pulse per cycle
        # where possible, within the native 60,000-sample buffer.
        plan["turn_rise_ms"]=turn_rise_ms(rev)
        plan["turn"]=turn
        plan["probe_steps"]=prefix+plan["probe_steps"]
    if abs(center)+budget>2147483647 or (budget>=rev and not registered and not turn):
        return dict(plan,reason="分解能または現在位置が微小試験の範囲外です。")
    limits=dict(zip(LIMIT_KEYS,(travel,2*a,following)))
    if hw.hold_candidate and (hw.base_profile.get("pulses_per_rev")!=rev or any(
            type(hw.base_profile.get(k))!=int or hw.base_profile[k]<v for k,v in limits.items())):
        return dict(plan,reason="既存の保持設定と今回の分解能・監視範囲が一致しません。")
    plan["motion"]=dict(pulses_per_rev=rev,center=center,budget=budget,
                        move_pulses=a,max_acceleration_pps2=6*a,**limits)
    envelope=turn or plan["motion"]
    sweep_accel=max(sweep_accel,envelope["max_acceleration_pps2"])
    for key,unit,value in (("max_velocity","pulse/s",envelope["max_velocity_pps"]),("max_acceleration","pulse/s²",max(6*a,sweep_accel)),
                           ("max_deceleration","pulse/s²",max(6*a,sweep_accel)),("following_error","pulse",following),
                           ("min_position","pulse",center-budget),("max_position","pulse",center+budget)):
        entry=scan.get("configured_limits",{}).get(key,{})
        if entry.get("unit")==unit and entry.get("source")=="scanned" and entry.get("value") is not None:
            if (value<entry["value"] if key=="min_position" else value>entry["value"]):
                return dict(plan,motion=None,reason=f"実機設定範囲外 {key}={entry['value']} {unit} (scanned) ／ 計画値 {value} {unit}")
    if peak is not None:
        # Only an explicitly reviewed machine limit can change input supervision.
        # Never derive it from a failed run, nominal speed or quantization.
        if not 2*a<=peak<=2147483647:
            return dict(plan,motion=None,reason=f"設備の実測速度上限が試験条件に合いません。feedback_peak_pps={peak}（設備・SDO制約後）条件 {2*a}〜2147483647")
        caps=[]
        if fixture:
            caps.append(fixture["max_velocity_pps"])
        if hw.hold_candidate:
            caps.append(hw.base_profile["max_velocity_pps"])
        entry=scan.get("configured_limits",{}).get("max_velocity",{})
        if entry.get("source")=="scanned" and entry.get("value") is not None:
            if entry.get("unit")=="pulse/s":
                caps.append(entry["value"])
            elif entry.get("unit")=="rpm":
                caps.append(int(Decimal(str(entry["value"]))*rev/60))
        if any(peak>cap for cap in caps):
            return dict(plan,motion=None,reason="指定した実測速度上限が治具・実機・既存設定の上限を超えます。")
        plan["feedback_peak_pps"]=peak
    plan["probe_pulses"]=q
    plan["resolution"]=res
    plan["speed_ceiling_rpm"]=speed_rates(a,limits["max_velocity_pps"])[-1]*60/rev
    if fixture:
        try:
            check_limits(fixture,dict(plan["motion"],**(turn or {})),ref["key"])
        except Conflict as exc:
            return dict(plan,motion=None,reason=str(exc))
    if sweep:
        plan.update(sweep=sweep,speed_ceiling_rpm=sweep["top"]*60/rev)
        # The first ramp must not ask for a faster command than the
        # one-turn trajectory or exceed the existing approved sweep.
        if turn and sweep["top"]*plan["turn_rise_ms"]<=1500*rev:
            plan["upper_first"]=True
    return plan


class Batch:
    def __init__(self,r,plan):
        self.id="AUTO-"+uuid.uuid4().hex
        self.plan=plan
        self.active=True
        self.cancelled=False
        self.history=[]
        self.skipped=[]
        self.coverage={}
        self.termination=None
        self.failure_class=None
        self.drive_status=None
        self.message="自動計測中"
        self.speed_only=plan.get("speed_only",False)
        self.queue=[dict(test,number=i) for i,test in enumerate(choices(r.hw.model),4)
                    if not self.speed_only or test["key"] in ("start","stable","speed")]
        self.preliminary=plan.get("characterize",False)
        self.probe_results=[]
        self.next_probe=None
        self.main_amplitude=None
        self.coarse_profile=None
        if self.preliminary:
            keys=("start","stable","speed","accel")
            self.pre_queue=[c for c in self.queue if c["key"] in keys]
            self.queue=[c for c in self.queue if c["key"] not in keys]
            if plan.get("upper_first"):
                self.pre_queue.sort(key=lambda c:c["key"]!="speed")
        else:
            self.pre_queue=[]
        self.route=[1,2,3]+[test["number"] for test in self.queue]
        self.ladder=[]
        self.label="01 通信確認"
        self.due=0
        self.status="NOT_VALIDATED"
        self.adaptive=Adaptive(plan.get("sweep"),plan.get("procedure"))
        self.normal_profile=None
        self.turn_phase=None
        self.trace=None
        self.manual_result=None
        self.probing=False
        self.coarse=None
        self.speed_guard=None
        self.partial_report=False
        self.completed=False
        self.last_run=None
        self.conditions=None
        self.preliminary_peaks=None
        self.required={k:None for k in ("gain","time_constant","delay","transfer_function","discrete_model","validation")}
        self.step=1
        self.approval=dict(step="現物・固定・独立停止・表示範囲の確認",
                           fixture_confirmed=True,isolation_confirmed=True if plan["fixture"] else None,
                           feedback_confirmed=True if plan.get("feedback_peak_pps") else None,
                           sweep_confirmed=True if plan.get("sweep") else None,
                           turn_confirmed=True if plan.get("turn") else None,
                           limits_confirmed=True if plan["motion"] else None,
                           at=datetime.now(timezone.utc).isoformat(),batch=self.id,plan=plan)
        r.events=[self.approval]

    def missing(self):
        second=(self.required.get("validation") or {}).get("selected")=="second_order"
        return [k for k,v in self.required.items() if v is None and not (second and k=="time_constant")]

    def view(self):
        nxt=("02 保持" if self.step==1 else "03 微小移動") if self.step<3 else (
            self.queue[0]["name"] if self.queue else "結果保存")
        if self.step==2 and not self.probing:
            nxt="02A 手回し" if self.plan.get("manual_probe") else "02B 粗チェック"
        if self.step==2 and self.preliminary and (self.probing or self.probe_results):
            nxt=("02B 移動応答の再確認" if self.probing and self.main_amplitude is None else
                 "02B "+self.pre_queue[0]["name"] if self.pre_queue else "03 微小移動")
        if self.next_probe and self.probing and len(self.probe_results)==1 and self.plan.get("upper_first"):
            nxt="02B 最高安定速度探索（上端から）"
        elif self.next_probe and not self.probing and self.conditions and self.conditions.get("rate"):
            nxt="02B 速度探索後、移動量を半減"
        elif self.next_probe:
            nxt=f"02B 最小動作探索 +{self.next_probe} pulse"
        if self.turn_phase:
            nxt="00 再スキャン"
        confirmed=[x["target_pulse"] for x in self.probe_results if x["passed"]]
        return dict(min_passing_probe_pulse=min(confirmed,default=None),preliminary_peaks=self.preliminary_peaks,probe_results=self.probe_results.copy(),main_amplitude=self.main_amplitude,
                    characterize=self.plan.get("characterize",False),speed_only=self.speed_only,route=self.route,ladder=self.ladder,
                    turn_phase=self.turn_phase,manual_result=self.manual_result,
                    manual_live=self.trace.live() if self.trace else None,
                    id=self.id,active=self.active,message=self.message,label=self.label,coarse=self.coarse,
                    coverage=self.coverage.copy(),drive_status=self.drive_status,termination=self.termination,failure_class=self.failure_class,
                    motion_block_reason=self.plan.get("reason") if not self.plan["motion"] else None,
                    guidance=self.plan.get("guidance"),
                    step=self.step,completed=self.completed,partial_report=self.partial_report,conditions=self.conditions,
                    next=None if not self.active else nxt if self.plan["motion"] else "結果保存",last_run=self.last_run,
                    decision=self.adaptive.reason,minimum=self.adaptive.minimum.copy(),
                    best_speed=self.adaptive.best_speed,speed_end=self.adaptive.speed_end,
                    speed_trials=[t.copy() for t in self.adaptive.speed_trials],
                    stable_increment=self.adaptive.stable_increment,
                    upper_first=self.plan.get("upper_first",False),
                    speed_ceiling_rpm=self.plan.get("speed_ceiling_rpm"),
                    motor_velocity=self.plan["motor_velocity"],
                    tracking_loss=self.adaptive.tracking_loss,speed_guard=self.speed_guard,motor_max_rpm=None,
                    measured_peaks=self.adaptive.observed.copy(),extra=self.adaptive.extra,
                    required=self.required,missing=self.missing(),
                    fixture=self.plan["fixture"],
                    history=self.history.copy(),skipped=self.skipped.copy(),identification=self.status)

    def save(self,r):
        folder=r.root/self.id
        folder.mkdir(exist_ok=True)
        data=dict(self.view(),approval=self.approval,model_ref=r.hw.ref,measurement_scope="current_batch")
        first=not (folder/"summary.json").exists()
        write_json(folder/"summary.json",data)
        if first:
            batch_report.begin(r.root,folder,data)
        if self.active and (self.step>=12 or (self.plan.get("characterize") and self.step==3)) and not (folder/"Preliminary_Model.json").exists():
            batch_report.preliminary(folder,data)
        if not self.active:
            batch_report.finish(r.root,folder,data)
            archive=asset_folder(r.root,r.hw.ref)/"automatic"
            archive.mkdir(exist_ok=True)
            write_json(archive/(self.id+".json"),data)

    def restore_profile(self,h):
        if self.normal_profile is not None:
            h.profile=self.normal_profile
            self.normal_profile=None

    def finish(self,r,message,failed=False):
        if self.trace:
            trace,self.trace=self.trace,None
            try:
                trace.close(r.root/self.id)
            except OSError as exc:
                message+=f" ／ 手回し波形保存失敗 {exc}"
        self.turn_phase=None
        self.restore_profile(r.hw)
        if failed and (self.step==10 or (r.hw.series and r.hw.series["recipe"]=="speed")) and not self.adaptive.speed_end:
            self.adaptive.speed_end=message
        if failed:
            self.failure_class=("TRACKING_LIMIT" if self.adaptive.tracking_loss else
                                getattr(r.hw,"meta",{}).get("failure_class") or self.failure_class or "INTERRUPTED")
            self.coverage[self.label]="interrupted"
        self.termination="interrupted" if failed else "communication_only" if not self.plan["motion"] else (
            "validated" if self.status=="VALIDATED" and not self.missing()
            else "model_incomplete")
        if self.speed_only and not failed:
            self.termination="speed_range_complete"
        if self.manual_result and not failed:
            self.termination="manual_measured"
        self.completed=not failed
        self.active=False
        self.message=message
        r.state="ABORTED" if failed else "RESULT"
        r.revision=uuid.uuid4().hex
        try:
            self.save(r)
        except (OSError,ValueError,KeyError) as exc:
            self.completed=False
            r.state="ABORTED"
            self.partial_report=False
            self.message+=f" ／ 一覧保存失敗 {exc}"

    def manual_action(self,r,action):
        if (self.turn_phase,action) not in (("ready","manual_begin"),("recording","manual_end")):
            raise Conflict("手回しの順序を確認してください。")
        try:
            if self.trace:
                trace,self.trace=self.trace,None
                trace.close(r.root/self.id)
                if trace.error:
                    raise Conflict(trace.error)
            report=probe_igh()
            if not report.get("ok") or identity(report)!=identity(r.discovery):
                raise Conflict("接続変更または機器未確認")
            point=handturn.read_point(report)
            if action=="manual_begin":
                self.trace=handturn.Trace(report,point)
                self.turn_phase="recording"
                self.message="02A 手回し記録中"
                r.revision=uuid.uuid4().hex
                r.last_seen=time.monotonic()
                return
            ref=r.discovery["inventory"][0]
            if len(trace.rows)<2 or not any(row[1]!=trace.rows[0][1] for row in trace.rows):
                raise Conflict("手回し中の位置変化を記録できませんでした。")
            record=handturn.finish(r.root,ref,trace.start,point)
            result=handturn.analyze(trace.rows,record,self.plan["resolution"]["encoder_per_rev"]["value"])
            write_json(r.root/self.id/"handturn.json",result)
            self.manual_result=result
            self.coverage[self.label]="measured"
            self.finish(r,"02A 手回し測定終了。新しい位置で再スキャンと範囲確認が必要です。")
        except (Conflict,OSError,ValueError,KeyError) as exc:
            self.finish(r,f"02A 手回し中断 ／ {exc}",True)

    def cancel(self,r):
        self.cancelled=True
        if r.hw.process:
            r.hw.request_stop()
            self.message="停止要求済み"
            r.revision=uuid.uuid4().hex
        else:
            self.finish(r,"停止しました。次の計測は開始しません。",True)

    def start(self,r):
        try:
            h=r.hw
            if time.monotonic()>=self.adaptive.deadline:
                raise Conflict("探索時間上限に到達")
            f=self.plan["fixture"]
            if f and registry(r.root).get(f["id"])!=f:
                raise Conflict("治具設定変更")
            if self.normal_profile is not None:
                sweep=self.adaptive.sweep
                if (not h.series or h.series["recipe"]!="speed" or h.signal["shape"]!=SHAPES.index("Ramp") or
                        not 0<h.signal["rate"]<=sweep["top"] or
                        h.signal["accel"]!=sweep["accel"]):
                    raise Conflict("工程10の承認範囲と波形が一致しません。")
                # Tighten the command and standstill guard for each lower step.
                cap=max(self.normal_profile["max_velocity_pps"],h.signal["rate"])
                h.profile=dict(h.profile,max_velocity_pps=cap)
            self.drive_status=None
            self.step=int(self.label[:2])
            self.coverage[self.label]="running"
            self.conditions=(h.signal.copy() if h.series else h.move_signal() if h.kind==2 else
                             dict(samples=h.target_count,limits=h.current_limits() if h.kind else None))
            r.events=[self.approval,dict(step=self.label,reason=self.adaptive.reason,
                                        previous=self.last_run,conditions=self.conditions)]
            self.save(r)
            h.start(r)
            self.last_run=h.run_id
            r.revision=uuid.uuid4().hex
        except (Conflict,OSError,ValueError) as exc:
            if r.hw.run_id and r.hw.run_id!=self.last_run:
                self.last_run=r.hw.run_id
            self.finish(r,f"{self.label} 開始中止 ／ {exc} ／ {r.hw.stop}",True)

    def advance(self,r):
        h=r.hw
        device=r.discovery["devices"][0]
        p=self.plan["motion"]
        if h.kind==0:
            if not p:
                self.coverage["02〜18"]="restricted"
                self.skipped.append("02〜18 "+self.plan["reason"])
                return self.finish(r,"01 通信確認のみ完了")
            if h.rest_reference["start"]!=p["center"] or h.rest_reference["span"]!=0:
                raise Conflict("スキャン位置から変化したため励磁を中止しました。")
            self.adaptive.reason="01でスキャン位置と静止を確認"
            h.apply_hold(dict(p,fixture_checked=self.approval["fixture_confirmed"],limits_checked=self.approval["limits_confirmed"],
                              pa002=h.scanned["drive_parameters"]["loop_mode"]["value"]))
            h.profile["hold_guard"]=dict(center=p["center"],serial=int(str(device["serial"]),0))
            h.kind=1
            self.label="02 現在位置保持"
        elif h.kind==1:
            if not h.hold_result or h.hold_result["position"]!=p["center"] or h.hold_result["span"]:
                raise Conflict("保持中に位置が変化したため移動を中止しました。")
            if self.plan.get("manual_probe"):
                self.turn_phase="ready"
                self.label="02A 手回し"
                self.coverage[self.label]="waiting"
                self.conditions=None
                self.message="手回し前の動力隔離を確認してください"
                r.revision=uuid.uuid4().hex
                self.save(r)
                return
            self.adaptive.reason="静止・保持ノイズと指令・エンコーダ分解能に基づく微小移動"
            h.passed=1
            h.kind=2
            target=self.plan["probe_pulses"]
            if self.preliminary:
                target=self.plan["probe_steps"][0]
                self.adaptive.reason=f"承認済みの粗い指令 +{target} pulse から小さい側へ探索"
            self.prepare_move(h,p,device,target)
            self.probing=True
            self.label="02B 粗チェック"
        elif self.probing:
            if not self.coarse or self.coarse["run_id"]!=h.run_id:
                raise Conflict("粗チェック結果不一致")
            if self.next_probe and len(self.probe_results)==1 and self.plan.get("upper_first"):
                if not self.coarse["passed"] or not self.pre_queue or self.pre_queue[0]["key"]!="speed":
                    raise Conflict("1回転確認または速度探索の計画が不完全です。")
                # Use the ordinary signal profile for all velocity tests.
                h.profile=dict(h.profile,**{k:p[k] for k in (*LIMIT_KEYS,"move_pulses","max_acceleration_pps2")})
                h.profile.pop("turn_rise_ms",None)
                h.suggestions=suggested_conditions(h)
                self.probing=False
                return self.next_recipe(r,h,device,p)
            if self.next_probe:
                target=self.next_probe
                self.next_probe=None
                self.label=f"02B 最小動作探索 +{target} pulse"
                self.adaptive.reason=f'{self.coarse["target_pulse"]} pulse ／ {self.coarse["reason"]}。承認範囲内で次の指令へ'
                self.prepare_move(h,p,device,target)
                return self.start(r)
            if not self.coarse["passed"] and not (self.preliminary and self.coarse_profile):
                raise Conflict("粗チェック未完了")
            if self.preliminary:
                # Restore the successful coarse command, not the last (smaller) trial.
                h.profile=self.coarse_profile.copy()
                self.probing=False
                h.suggestions=suggested_conditions(h)
                return self.next_recipe(r,h,device,p)
            self.probing=False
            self.adaptive.reason="粗チェックで正方向の応答を確認。承認済みの03指令へ"
            self.prepare_move(h,p,device,p["move_pulses"])
            self.label="03 微小移動"
        else:
            if not h.series:
                if h.rows[-1][3]-h.rows[0][3]<self.plan["probe_pulses"]:
                    raise Conflict("03で正方向の移動を確認できません。")
                if h.experiment_problem():
                    raise Conflict(h.experiment_problem())
            else:
                s=h.series
                if len(s["results"])!=s["index"]+1:
                    raise Conflict("解析結果がありません。")
                if s["index"]+1<len(s["plans"]):
                    if s["recipe"]=="identify" and not s.get("candidate"):
                        if self.adaptive.longer_chirp(h):
                            return self.start(r)
                        self.coverage[self.label]="unidentifiable"
                        self.skipped.append("18 独立検証用の同定モデル未取得。追加計測の適用条件外または予算到達")
                    else:
                        s["index"]+=1
                        h.run_id=None
                        h.rows=[]
                        return self.start(r)
                if s.get("upper_first"):
                    if not self.adaptive.best_speed or not self.next_probe:
                        raise Conflict("上端の再現確認または後続の移動計画がありません。")
                    self.restore_profile(h)
                    target=self.next_probe
                    self.next_probe=None
                    self.probing=True
                    self.label=f"02B 最小動作探索 +{target} pulse"
                    self.adaptive.reason="定速探索を終了。1回転の半分から移動量を縮小"
                    self.prepare_move(h,p,device,target)
                    return self.start(r)
            return self.next_recipe(r,h,device,p)
        self.start(r)

    def prepare_move(self,h,p,device,amplitude):
        turn=None
        if amplitude>p["move_pulses"]:
            turn=self.plan.get("turn")
            if not turn or not self.approval.get("turn_confirmed") or amplitude not in self.plan["probe_steps"]:
                raise Conflict("承認済みの1回転探索範囲外です。")
            p=dict(p,max_travel_pulses=amplitude+p["max_following_pulses"],
                   max_velocity_pps=2*amplitude,max_acceleration_pps2=6*amplitude)
        h.apply_motion(dict(p,move_pulses=amplitude,approved=True,allow_characterization=True,
                            min_position_pulses=p["center"]-p["budget"],
                            max_position_pulses=p["center"]+p["budget"]),device,turn=turn)
        if "feedback_peak_pps" in self.plan:
            h.profile["feedback_peak_pps"]=self.plan["feedback_peak_pps"]

    def next_recipe(self,r,h,device,p):
        self.restore_profile(h)
        queue=self.pre_queue if self.preliminary else self.queue
        while queue:
            c=queue.pop(0)
            name=f'{c["number"]:02} '+c["name"]
            key=c["key"]
            if key=="speed":
                name="10 段階昇速・最高安定回転数"
            if key=="accel":
                name+="・減速・速度ステップ応答（加速度制限付き）"
            if self.preliminary:
                name="02B "+name[3:]
            if self.preliminary and key in ("start","stable","speed") and key not in h.suggestions:
                raise Conflict(name+" ／ suggestions."+key+"=null（今回の波形・許容範囲で生成不可）")
            if self.speed_only and key not in h.suggestions:
                raise Conflict(name+" の対応条件がありません。段階昇速を中止しました。")
            if key not in h.suggestions:
                self.coverage[name]="restricted" if c["supported"] else "unsupported"
                self.skipped.append(name+(" ／ 承認範囲内で条件を生成できません" if c["supported"] else " ／ 非対応"))
                continue
            try:
                upper_first=key=="speed" and self.preliminary and self.plan.get("upper_first")
                cfg=self.adaptive.conditions(h,c,upper_first=upper_first)
                if key=="speed" and self.adaptive.sweep:
                    sweep=self.adaptive.sweep
                    if (not self.approval["sweep_confirmed"] or
                            h.profile.get("feedback_peak_pps")!=sweep["peak"] or
                            cfg["points"][-1]!=sweep["top"]):
                        raise Conflict("承認した探索条件との不一致")
                    # Only this recipe uses the separate command limit
                    # approved at 00. No limit is learned from trip data.
                    self.normal_profile=h.profile
                    h.profile=dict(h.profile,max_velocity_pps=sweep["top"],
                                   max_travel_pulses=sweep["travel"],max_acceleration_pps2=sweep["accel"])
                h.prepare_experiment(cfg,device)
                if self.preliminary and key=="start":
                    h.series["probe_distance"]=self.main_amplitude
                    for trial in h.series["plans"]:
                        self.adaptive.tune_start(h,trial)
                self.adaptive.tune(h)
                if upper_first:
                    h.series["upper_first"]=True
                    h.series["plans"].reverse()
                    cfg["points"]=list(reversed(cfg["points"]))
                    name="02B 最高安定速度探索（上端から）"
                if self.preliminary and key in ("start","stable"):
                    s=h.series
                    s["descending"]=True
                    if key=="stable" and "start" in self.adaptive.minimum:
                        s["plans"]=[v for v in s["plans"] if v["point"]>=self.adaptive.minimum["start"]]
                        if not s["plans"]:
                            raise Conflict("起動確認済みの範囲に安定速度の探索点がありません。")
                    s["plans"].reverse()
                    self.adaptive.reason=f'大きい側の {s["plans"][0]["point"]} pulse/s から下げ、最小候補を再確認'
                if key=="speed":
                    self.ladder=[dict(pps=n,rpm=n*60/p["pulses_per_rev"]) for n in cfg["points"]]
            except Conflict as exc:
                if self.speed_only or self.preliminary:
                    raise
                self.restore_profile(h)
                self.coverage[name]="restricted"
                self.skipped.append(name+" ／ 条件制約 "+str(exc))
                h.series=None
                continue
            self.label=name
            break
        else:
            if self.preliminary:
                if not self.adaptive.best_speed:
                    raise Conflict("best_speed=null ／ 今回の02Bで2走の安定速度確認が必要です。")
                self.preliminary_peaks=self.adaptive.observed.copy()
                self.preliminary=False
                self.label="03 微小移動"
                self.adaptive.reason="今回の02Bで追従と停止を確認した移動量で本計測"
                self.prepare_move(h,p,device,self.main_amplitude)
                return self.start(r)
            if self.speed_only:
                best=self.adaptive.best_speed
                if not best or best["target_pps"]!=self.plan["sweep"]["top"]:
                    raise Conflict("承認範囲上端の安定回転を確認できませんでした。")
                return self.finish(r,"段階昇速終了 ／ 承認範囲の上端まで2走確認。モーターの限界は未確定です。")
            return self.finish(r,"自動計測終了")
        self.start(r)

    def tick(self,r):
        h=r.hw
        try:
            if h.process:
                h.tick(r)
                if h.process:
                    return
                self.drive_status=h.meta.get("drive_status")
                if self.probing:
                    self.coarse=h.meta.get("coarse")
                    if self.coarse:
                        self.probe_results.append(self.coarse)
                if self.step==10 or (h.series and h.series["recipe"]=="speed"):
                    issue=h.meta.get("first_issue") or {}
                    if (issue.get("reason")==14 and issue.get("valid") and not issue.get("output_check")
                            and all(type(issue.get(k)) is int for k in ("position","command"))):
                        lag=issue["command"]-issue["position"]
                        if abs(lag)>h.meta["effective_limits"]["max_following_pulses"]:
                            self.speed_guard=dict(run=h.run_id,tracking_error_pulse=lag,
                                                  target_pps=self.conditions["rate"],
                                                  samples=issue.get("samples"))
                if (self.probing and h.exit_code==14 and not h.blocked and not self.cancelled
                        and not h.cancelled and self.coarse and self.coarse.get("partial")):
                    # The drive has stopped. Only evaluate dependencies and saved data.
                    self.partial_report=True
                    self.coverage["03 微小移動"]="restricted"
                    for test in self.pre_queue+self.queue:
                        label=f'{test["number"]:02} '+test["name"]
                        self.coverage[label]="restricted" if test["supported"] else "unsupported"
                    self.skipped.append(("03・06・07・10" if self.speed_only else "03〜18")+" ／ 02Bの監視上限超過により運動試験を省略")
                    return self.finish(r,f"{self.label} 中断 ／ {h.message} ／ {h.stop}",True)
                if r.state!="RESULT" or h.blocked or self.cancelled or h.cancelled:
                    return self.finish(r,f"{self.label} 中断 ／ {h.message} ／ {h.stop} {h.save_error}",True)
                self.coverage[self.label]="measured"
                self.status=h.meta["identification_status"]
                self.history.append(dict(label=self.label,run=h.run_id,analysis=h.analysis,
                                         conditions=self.conditions,reason=self.adaptive.reason,
                                         summary=h.summary,drive_status=self.drive_status,metrics=h.meta.get("metrics")))
                if self.status=="VALIDATED":
                    identified=json.loads((h.folder/"identified_model.json").read_text(encoding="utf8"))
                    for key in self.required:
                        self.required[key]=identified["identified_model"][key]["value"]
                if self.plan["motion"] and h.kind and h.summary["speed"]>=h.meta["effective_limits"]["max_velocity_pps"]:
                    raise Conflict("速度上限到達。追加運転を禁止しました。")
                if self.plan["motion"] and h.kind and h.summary["error"]>=self.plan["motion"]["max_following_pulses"]:
                    limit=self.plan["motion"]["max_following_pulses"]
                    hits=[row[0] for row in h.rows if abs(row[2]-row[3])>=limit]
                    end_error=h.rows[-1][2]-h.rows[-1][3]
                    detail=dict(limit_pulse=limit,peak_pulse=h.summary["error"],samples=len(hits),
                                first_seq=hits[0],last_seq=hits[-1],end_error_pulse=end_error)
                    self.history[-1]["following_guard"]=detail
                    self.failure_class="GUARD_LIMIT"
                    raise Conflict(f"{self.label} 偏差上限到達。最大 {h.summary['error']} ≥ AUTO上限 {limit} pulse"
                                   f" ／ 該当 {len(hits)} 点（初回 #{hits[0]}）／ 終端偏差 {end_error:+d} pulse"
                                   " ／ 計測終了後にPythonが次の運転を停止しました。")
                if self.probing:
                    c=self.coarse
                    if not c or c["run_id"]!=h.run_id or h.exit_code!=0:
                        raise Conflict("粗チェック結果不一致")
                    if not self.preliminary:
                        if not c["passed"]:
                            raise Conflict(c["reason"])
                    else:
                        steps=self.plan["probe_steps"]
                        n=len(self.probe_results)
                        if n>len(steps) or c["target_pulse"]!=steps[n-1]:
                            raise Conflict("粗チェック指令と探索計画が一致しません")
                        if c["target_pulse"]>self.plan["motion"]["move_pulses"]:
                            if not c["passed"]:
                                raise Conflict(f'1回転からの探索 +{c["target_pulse"]} pulse ／ '+c["reason"])
                            self.next_probe=steps[n]
                        elif self.coarse_profile is None:
                            if not c["passed"]:
                                raise Conflict(c["reason"]+" ／ 微小指令で応答未確認のため縮小探索を中止")
                            self.coarse_profile=h.profile.copy()
                            self.main_amplitude=c["target_pulse"]
                            self.next_probe=steps[n]
                        elif not c["passed"]:
                            if not c.get("weak_response"):
                                raise Conflict(c["reason"])
                            if sum(x.get("weak_response")=="returned" for x in self.probe_results)>1:
                                raise Conflict("逆方向への変位が複数試行で発生。方向設定と位置波形を確認してください")
                            if n<len(steps):
                                self.next_probe=steps[n]
                self.adaptive.observe(h)
                self.save(r)
                self.due=time.monotonic()+.4
            elif time.monotonic()-r.last_seen>1:
                self.finish(r,"画面の通信断により中断",True)
            elif self.turn_phase:
                if self.trace and self.trace.error:
                    self.finish(r,"02A 手回し中断 ／ "+self.trace.error,True)
                elif time.monotonic()>=self.adaptive.deadline:
                    self.finish(r,"02A 待機時間超過",True)
            elif time.monotonic()>=self.due:
                self.advance(r)
        except (Conflict,OSError,ValueError,KeyError,TypeError) as exc:
            if h.process:
                self.cancel(r)
            else:
                self.finish(r,f"自動計測中断 ／ {exc}",True)
