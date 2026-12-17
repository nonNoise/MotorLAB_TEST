import uuid
import time
import threading
from .hardware import Hardware, NAMES, HOLD_COUNTS, identity
from datetime import datetime, timezone

from .commissioning import probe_igh, igh_availability
from . import simulator
from . import inventory as inventory_module
from .runner import DemoRunner, Conflict
from .inventory import inventory, dump_dictionary
from .models import asset_folder
from .runner import write_json
from . import handturn
from .automatic import Batch, offer, select_tests, select_level
from . import loads
from .fixtures import registry, confirm


class WorkbenchRunner(DemoRunner):
    def read_dictionary(self):
        """Read the whole object dictionary in the background and save it
        next to the scan. The summary is shared with the AUTO batch."""
        refs=self.discovery.get("inventory") or []
        tool=self.discovery.get("executable")
        if self.backend!="igh" or not self.discovery.get("ok") or len(refs)!=1 or not tool:
            return
        ref=refs[0]
        info=ref["object_dictionary"]=dict(status="読取中",count=None,total=None,file=None)
        device=self.discovery["devices"][0]
        root=self.root
        def work():
            try:
                data=dump_dictionary(tool,device)
                path=asset_folder(root,ref)/"scans"/(ref["scan"]+".dictionary.json")
                write_json(path,dict(scan=ref["scan"],device={k:device.get(k) for k in ("vendor_id","product_code","revision","serial")},**data))
                info.update(status=data["status"],count=data["count"],total=data["total"],
                            complete=data["complete"],file=str(path.relative_to(root)))
            except Exception as exc:  # recorded, never stops the scan
                info.update(status=f"読取失敗 {exc}")
        threading.Thread(target=work,daemon=True,name="object-dictionary").start()


    def __init__(self, root):
        self.preview = None
        self.hw = None
        self.automatic=self.auto_offer=None
        self.turn_start=None
        self.turn_result=None
        # Demo = the same IgH path (00 scan, AUTO 01-13, 14, load stages) on a
        # simulated axis; IgH is never touched while simulated is True.
        self.backend = "igh"
        self.simulated = True
        self.sim = simulator.Simulator()
        inventory_module.SIMULATORS[simulator.TOOL] = self.sim
        self.setup_complete = False
        self.discovery = None
        super().__init__(root)
        self.fixtures={}

    def _probe(self):
        return self.sim.probe() if self.simulated else probe_igh()

    def _hardware(self):
        return Hardware(self.sim if self.simulated else None)

    def action(self, client, action, payload):
        with self.lock:
            if self.automatic and self.automatic.active:
                if action in ("manual_begin","manual_end"):
                    if (client!=self.owner or payload.get("revision")!=self.revision or
                            payload.get("manual_confirmed") is not True or time.monotonic()-self.last_seen>1):
                        raise Conflict("手回しの画面と確認条件を確認してください。")
                    self.automatic.manual_action(self,action)
                    return self.snapshot(client)
                if client!=self.owner or action not in ("auto_stop","stop"):
                    raise Conflict("自動計測中は停止のみ操作できます。")
                self.automatic.cancel(self)
                return self.snapshot(client)
            if self.automatic and action not in ("backend","setup_reset"):
                raise Conflict("自動計測終了後は工程00で再スキャンしてください。")
            self.own(client)
            if payload.get("revision") != self.revision:
                raise Conflict("画面を更新してから操作してください。")
            if self.turn_start and action not in ("turn_end","turn_cancel"):
                raise Conflict("手回し測定中です。軸から手を離し、測定を終了してください。")
            if action=="auto_start":
                plan=self.auto_offer
                if not plan or payload.get("auto_token")!=plan["token"] or not self.preview or self.setup_complete:
                    raise Conflict("再スキャンして計測範囲を確認してください。")
                if plan.get("speed_only") and (not plan.get("sweep") or not plan["motion"] or payload.get("manual_probe")):
                    raise Conflict(plan.get("reason") or "段階昇速の条件を再確認してください。")
                if plan.get("characterize") and (payload.get("manual_probe") or not plan["motion"]):
                    raise Conflict(plan.get("reason") or "今回のスキャンと設備条件を確認してください。")
                confirm(plan,payload)
                plan=dict(plan,tests=select_tests(self.preview.model,payload.get("tests")),level=select_level(payload.get("level")),
                          load=loads.select(payload.get("load")))
                if self.simulated:
                    self.sim.load=plan["load"]
                if payload.get("manual_probe"):
                    if plan["fixture"] or not plan["motion"]:
                        raise Conflict("02Aは無負荷で保持可能な場合のみ選択できます。")
                    plan=dict(plan,manual_probe=True)
                base=self.preview.base_profile
                self.action(client,"setup_confirm",payload)
                if not self.hw or self.hw.base_profile!=base or not self.hw.ref or self.hw.ref["scan"]!=plan["scan"]:
                    raise Conflict(self.discovery.get("message") if not self.discovery["ok"] else "設定または接続変更。工程00から再確認してください。")
                self.automatic=Batch(self,plan)
                self.automatic.start(self)
                return self.snapshot(client)
            if action in ("turn_start","turn_end","turn_cancel","apply_hold","backend","setup_reset","discover","setup_confirm"):
                self.auto_offer=None
            if action in ("turn_start","turn_end","turn_cancel"):
                refs=(self.discovery or {}).get("inventory",[])
                if self.simulated:
                    raise Conflict("デモ（模擬軸）では手回し測定はできません。")
                if (self.backend!="igh" or self.setup_complete or not self.preview or len(refs)!=1 or
                        not refs[0]["known"] or not self.discovery["ok"] or payload.get("manual_confirmed") is not True):
                    raise Conflict("工程00で機器と手回しの条件を確認してください。")
                if action=="turn_cancel":
                    if not self.turn_start:
                        raise Conflict("手回し測定中ではありません。")
                    self.turn_start=None
                    self.turn_result=None
                    self.preview=None
                    self.discovery=None
                else:
                    if (action=="turn_end")!=bool(self.turn_start):
                        raise Conflict("開始位置から測定してください。")
                    if self.turn_start and self.turn_start.get("invalid"):
                        raise Conflict("接続変更後は中止して再スキャンしてください。")
                    check=self._probe()
                    if not check["ok"] or identity(check)!=identity(self.discovery):
                        if self.turn_start:
                            self.turn_start["invalid"]=True
                            self.revision=uuid.uuid4().hex
                        raise Conflict("接続状態が変わりました。手回しを中止し、再スキャンしてください。")
                    point=handturn.read_point(check)
                    if action=="turn_start":
                        fresh=self._hardware()
                        self.turn_start=point
                        self.turn_result=None
                        self.preview=fresh
                        self.preview.scanned=refs[0]["settings"]
                    else:
                        self.turn_result=handturn.finish(self.root,refs[0],self.turn_start,point)
                        self.turn_start=None
                self.revision=uuid.uuid4().hex
                return self.snapshot(client)
            if action in ("backend", "setup_reset"):
                if self.state in ("RUNNING", "SAVING", "SAVE_FAILED"):
                    raise Conflict("停止と保存の完了後に切り替えてください。")
                backend = payload.get("backend") if action == "backend" else ("demo" if self.simulated else "igh")
                if backend not in ("demo", "igh"):
                    raise Conflict("デモまたはIgHを選択してください。")
                if backend == "igh" and not igh_availability()["available"]:
                    raise Conflict("この環境ではIgHを利用できません。デモを選択してください。")
                fixtures=registry(self.root)
                simulated=backend=="demo"
                backend="igh"
                self.simulated=simulated
                self.sim=simulator.Simulator()
                inventory_module.SIMULATORS[simulator.TOOL]=self.sim
                self.preview = None
                self.hw = None
                self.turn_result=None
                self.automatic=None
                self.fixtures=fixtures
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
                if action=="discover":
                    self.turn_result=None
                changed=False
                prior = self.discovery
                self.discovery = self._probe()
                self.discovery = dict(self.discovery)
                if self.backend=="igh":
                    if action=="setup_confirm" and prior and prior.get("inventory") and self.discovery["ok"]:
                        if len(prior["devices"])!=1 or identity(prior)!=identity(self.discovery):
                            self.preview=None
                            self.discovery.update(ok=False,code="CHANGED",message="機器変更を検出。再スキャンしてください。")
                        elif prior["inventory"][0].get("detailed"):
                            old=prior["inventory"][0]
                            try:
                                refs=inventory(self.root,self.discovery,old["label"],verify=old)
                            except OSError as exc:
                                refs=[]
                                self.discovery.update(ok=False,code="SAVE",message=f"スキャン保存失敗 {exc}")
                            self.discovery["inventory"]=refs
                            if len(refs)!=1 or not refs[0]["detailed"]:
                                if self.discovery["ok"]:
                                    self.discovery.update(ok=False,code="SCAN",message="設定の再読取に失敗しました。")
                            else:
                                fresh=refs[0]
                                changed=fresh["scan"]!=old["scan"]
                                if changed and self.turn_result and self.turn_result["scan"]==old["scan"]:
                                    # Hand turning intentionally changes 6064. Require the new
                                    # endpoint and every other object to match the reviewed scan.
                                    def without_position(ref):
                                        detail=ref["details"].copy()
                                        detail["sdo_objects"]=dict(detail.get("sdo_objects",{}))
                                        detail["sdo_objects"].pop("6064:00",None)
                                        return detail
                                    if (old.get("bus_capabilities")==fresh.get("bus_capabilities") and
                                            old["template_sha256"]==fresh["template_sha256"] and
                                            fresh["settings"].get("position_pulse")==self.turn_result["end"]["position"]["value"] and
                                            without_position(old)==without_position(fresh)):
                                        changed=False
                                        self.turn_result=dict(self.turn_result,original_scan=old["scan"],scan=fresh["scan"])
                        else:
                            self.discovery["inventory"]=prior["inventory"]
                    else:
                        try:
                            self.discovery["inventory"]=inventory(self.root,self.discovery,
                                simulator.ASSET if self.simulated else payload.get("asset_id",""))
                            self.read_dictionary()
                        except OSError as exc:
                            self.discovery.update(ok=False,code="SAVE",message=f"スキャン保存失敗 {exc}")
                self.revision = uuid.uuid4().hex
                previous = self.preview
                self.preview = self._hardware() if self.backend=="igh" and self.discovery["ok"] else None
                if self.preview and self.discovery.get("inventory"):
                    self.preview.scanned=self.discovery["inventory"][0]["settings"]
                if changed:
                    self.turn_result=None
                    self.discovery.update(ok=False,code="SETTINGS_CHANGED",
                        message="工程00で設定値・位置または読取状態の変化を検出しました。最新値を表示しています。停止を確認して再スキャンしてください。")
                    self.preview=None
                if action=="discover" and self.preview:
                    self.fixtures=registry(self.root)
                    fid=payload.get("fixture_id","")
                    if fid and fid not in self.fixtures:
                        raise Conflict("治具を再選択してください。")
                    speed_only=payload.get("speed_only",False)
                    characterize=payload.get("characterize",False)
                    if characterize and speed_only:
                        raise Conflict("計測経路の指定が重複しています。")
                    self.auto_offer=offer(self.preview,self.discovery,self.fixtures.get(fid),
                                          payload.get("feedback_rpm",""),characterize or speed_only or payload.get("explore",False),
                                          characterize=characterize,one_rev=payload.get("one_rev",False),
                                          min_rpm=payload.get("min_rpm",""))
                    if speed_only and self.auto_offer:
                        self.auto_offer["speed_only"]=True
                        if not self.auto_offer.get("sweep"):
                            self.auto_offer.update(motion=None,reason=self.auto_offer.get("reason") or
                                "段階昇速には登録治具または設備で確認済みの瞬時速度上限が必要です。手回しのピークは使いません。")
                if action=="setup_confirm" and previous and previous.session_hold and self.preview:
                    if (identity(prior)!=identity(self.discovery) or
                            previous.base_profile!=self.preview.base_profile):
                        raise Conflict("機器または元の設定が変わりました。今回の設定を解除しました。再確認してください。")
                    self.preview = previous
                if action == "setup_confirm" and self.discovery["ok"]:
                    if self.backend == "igh":
                        self.hw,self.preview = self.preview,None
                        refs=self.discovery.get("inventory",[])
                        if self.turn_result and (not refs or self.turn_result["scan"]!=refs[0]["scan"]):
                            self.turn_result=None
                        self.hw.turn_result=self.turn_result
                        if refs:
                            self.hw.ref={k:refs[0][k] for k in ("key","asset","scan","template_sha256")}
                            self.hw.supported=refs[0]["tests"]
                    self.setup_complete = True
                self.last_seen = __import__("time").monotonic()
            elif action=="apply_hold" and not self.setup_complete:
                if self.backend!="igh" or self.preview is None or not self.discovery["ok"]:
                    raise Conflict("工程00で機器を確認してから設定してください。")
                self.preview.apply_hold(payload.get("hold"))
                self._invalidate()
            else:
                if not self.setup_complete:
                    raise Conflict("工程00の機器確認と確認完了・OKが必要です。")
                if self.backend == "igh":
                    hw = self.hw
                    if action == "hw_select" and self.state != "RUNNING" and not hw.blocked:
                        k = payload.get("step")
                        if type(k) is not int or k not in range(len(NAMES)) or k > hw.passed+1:
                            raise Conflict("前の試験が未完了です。")
                        if k!=2 and hw.session_motion:
                            hw.profile=hw.hold_profile
                            hw.session_hold=True
                            hw.session_motion=False
                            hw.passed=min(hw.passed,1)
                        if k!=hw.kind:
                            hw.hold_index=0
                        hw.series=None
                        hw.rejection=None
                        hw.kind = k
                        hw.run_id = None
                        hw.rows = []
                        hw.message = "試験前の確認を行ってください。"
                        self._invalidate()
                    elif action=="finish_hold":
                        if (hw.kind!=1 or self.state!="RESULT" or hw.blocked or hw.process or
                                not hw.hold_result or hw.hold_result["run_id"]!=hw.run_id):
                            raise Conflict("保持試験の正常終了と停止確認が必要です。")
                        hw.passed=1
                        hw.kind=2
                        hw.rows=[]
                        hw.run_id=None
                        hw.message="保持結果を確認しました。移動条件を確認してください。"
                        self._invalidate()
                    elif action=="apply_motion":
                        if (hw.kind!=2 or hw.passed<1 or hw.blocked or hw.process or
                                self.state!="SETUP" or self.acks or hw.series):
                            raise Conflict("工程03の準備画面で移動条件を確認してください。")
                        hw.apply_motion(payload.get("motion"),self.discovery["devices"][0])
                        self._invalidate()
                    elif action=="experiment" and self.state in ("SETUP","RESULT") and not hw.blocked:
                        hw.prepare_experiment(payload.get("experiment") or {},self.discovery["devices"][0])
                        self._invalidate()
                    elif action=="next_point":
                        series=hw.series
                        if (not series or self.state!="RESULT" or hw.blocked or hw.process is not None or
                                len(series["results"])!=series["index"]+1 or series["index"]+1>=len(series["plans"]) or
                                (series["recipe"]=="identify" and not series.get("candidate"))):
                            raise Conflict("計測と停止確認が必要です。")
                        series["index"]+=1
                        hw.run_id=None
                        hw.rows=[]
                        hw.message="次の信号、移動範囲、停止手段を確認してください。"
                        self._invalidate()
                    elif action=="next_hold":
                        if (hw.kind!=1 or self.state!="RESULT" or hw.blocked or
                                hw.hold_index>=len(HOLD_COUNTS)-1 or hw.process is not None):
                            raise Conflict("現在の保持試験の完了と停止確認が必要です。")
                        hw.hold_index+=1
                        hw.run_id=None
                        hw.rows=[]
                        hw.message="次の保持時間で条件を確認してください。"
                        self._invalidate()
                    elif action == "apply_hold":
                        if (self.state!="SETUP" or hw.kind!=1 or hw.passed<0 or hw.blocked or
                                hw.process is not None or self.acks):
                            raise Conflict("工程01の完了後、工程02の準備画面で設定してください。")
                        hw.apply_hold(payload.get("hold"))
                        self._invalidate()
                    elif action == "hw_confirm" and self.state=="SETUP" and not hw.info()["problem"]:
                        self.acks = ["無負荷・固定・独立停止・条件確認"]
                        self.events.append(dict(step=self.acks[0],at=datetime.now(timezone.utc).isoformat()))
                        self.state="READY"
                    elif ((action=="hw_start" and self.state=="READY" and self.acks) or
                          (action=="start_communication" and self.state=="SETUP" and hw.kind==0 and
                           not hw.info()["problem"] and not hw.process)):
                        if action=="start_communication":
                            self.acks=["無負荷・固定・独立停止・通信条件確認"]
                            self.events.append(dict(step=self.acks[0],at=datetime.now(timezone.utc).isoformat()))
                        try:
                            hw.start(self)
                        except Exception:
                            self._invalidate()
                            raise
                    elif action == "stop" and self.state=="RUNNING":
                        hw.request_stop()
                    else:
                        raise Conflict("実機試験の順序を確認してください。")
                    self.revision=uuid.uuid4().hex
                    return self.snapshot(client)
                result = super().action(client, action, payload)
                if action != "restart":
                    return result
                self.setup_complete = False
                self.discovery = None
            return self.snapshot(client)

    def snapshot(self, client):
        with self.lock:
            result = super().snapshot(client)
            result.update(fixtures=list(self.fixtures.values()),auto_offer=self.auto_offer,automatic=self.automatic.view() if self.automatic else None)
            result.update(backend=self.backend, simulated=self.simulated, setup_complete=self.setup_complete,
                          turn_start=self.turn_start,turn_result=self.turn_result,
                          discovery=self.discovery, motion_available=self.backend == "demo",
                          igh=igh_availability())
            if not self.setup_complete:
                result.update(state="COMMISSIONING", hold_setup=self.preview.hold_setup() if self.preview else None,
                              message="工程00：セットアップと機器確認を完了してください。")
            elif self.backend == "igh":
                info = self.hw.info()
                result.update(state="HARDWARE_PENDING", hardware=info,
                              hardware_state=self.state, stop_status=self.hw.stop,
                              message=self.hw.message, motion_available=not info["problem"] and self.hw.kind>0)
            return result

    def tick(self):
        with self.lock:
            if self.automatic and self.automatic.active:
                self.automatic.tick(self)
            elif self.hw:
                self.hw.tick(self)
            else:
                super().tick()

    def shutdown(self):
        if self.automatic and self.automatic.active:
            self.automatic.cancel(self)
        if self.hw and self.hw.process:
            self.hw.request_stop()
            while self.hw.process:
                self.tick()
                time.sleep(.02)
        elif self.state=="RUNNING":
            self._collect()
            self._finish(False,"デモサーバー終了による中断")
