"""MotorLab IPC v1. One control connection and one data socket per run."""
import array
import json
import os
import socket
import struct
import uuid
from pathlib import Path

from .runner import Conflict
from .models import fingerprint
from .commissioning import MODEL

FRAME = struct.Struct("<4sHHII10q")


def endpoint():
    return Path(os.getenv("MOTORLAB_RUNTIME_DIR") or f"/tmp/motorlab-{getattr(os,'getuid',lambda:0)()}") / "control.sock"


def decode(packet, expected):
    if len(packet)!=FRAME.size:
        raise ValueError("invalid waveform size")
    magic, version, kind, size, seq, *values = FRAME.unpack(packet)
    if (magic,version,kind,size,seq,values[0]) != (b"MLAB",1,1,80,expected,expected):
        raise ValueError("invalid waveform header or sequence")
    return tuple(values)


CONFIG_REASONS = {
    "CONFIG": "旧Cエンジンが設定を拒否しました。詳細は未取得です。Cを更新・再起動してください。",
    "CONFIG_WAVE": "波形転送用ソケットの形式が不正です。",
    "CONFIG_CONFIRM": "開始確認がありません。",
    "CONFIG_ARGS": "試験種別・引数・サンプル数が不正です。",
    "CONFIG_HOLD": "保持専用設定が不正です。移動指令は許可されません。",
    "CONFIG_IDENTITY": "機種または識別値がCの機種モデルと一致しません。",
    "CONFIG_NO_PROFILE": "C側の機器設定が未指定です。",
    "CONFIG_PROFILE_READ": "C側の設定ファイルを開けないか、JSONが不正です。",
    "CONFIG_ENABLE": "C側の励磁許可がありません。",
    "CONFIG_RESOLUTION": "C側の指令分解能が設定範囲外です。",
    "CONFIG_MOVE": "移動量が未設定・不正またはC側と不一致です。",
    "CONFIG_TRAVEL": "移動上限が未設定・不正またはC側と不一致です。",
    "CONFIG_VELOCITY": "速度上限が未設定・不正またはC側と不一致です。",
    "CONFIG_FOLLOWING": "偏差上限が未設定・不正またはC側と不一致です。",
    "CONFIG_RANGE": "移動量と上限の組み合わせが不正です。",
    "CONFIG_SIGNAL": "拡張試験の許可・信号条件・絶対位置・加速度の設定を確認してください。",
}


class StartRejected(Conflict):
    """Matched negative START acknowledgement, before the C worker was forked."""
    def __init__(self,code,command,kind):
        self.code=code
        hint=""
        if kind==1:
            hint=" 工程02の設定を開き、実機値と上限を確認して「今回の試験に反映」を押してください。"
        elif command in ("START_SESSION_SIGNAL","START_SESSION_MOVE"):
            hint=" 工程03の移動条件とC側のプロファイルを確認してください。"
        elif kind==2:
            hint=" CとPythonの移動用設定を照合してください。保持専用設定は使用できません。"
        super().__init__(f"試験未開始 [{code} / {command}] {CONFIG_REASONS[code]}{hint}")


class Engine:
    def __init__(self, session, run, args, backend="igh", hold_profile=None, signal_plan=None, motion_profile=None, extended=False, automatic=False):
        self.session = session.removeprefix("SESSION-")
        self.run = run.removeprefix("IGH-")
        self.control = socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.control.settimeout(.3)
        self.wave, sender = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.wave.settimeout(25)
        self.first_issue = None
        self.stopping = False
        self.invalid = False
        self.maximum=sum(signal_plan[k] for k in ("pre","duration","post")) if signal_plan else 4000
        try:
            self.control.connect(str(endpoint()))
            hello = self.request("HELLO")
            if hello.get("model_hash")!=fingerprint(MODEL):
                raise Conflict("CとPythonのモデルが不一致です。Cを再ビルドしてください。")
            if automatic and hello.get("supervisor")!=1:
                raise Conflict("自動計測対応のCエンジンを再ビルドして起動してください。")
            if motion_profile and "feedback_peak_pps" in motion_profile:
                if not automatic or hello.get("feedback_guard")!=1:
                    raise Conflict("実測速度の独立監視に対応したCエンジンが必要です。再ビルドしてください。")
            if hello["backend"]!=backend:
                raise Conflict("Cエンジンの種別が一致しません。")
            payload = {"args":args,"confirmed":True}
            if signal_plan is not None:
                payload.update(signal=signal_plan,motion_confirmed=True)
                if motion_profile is not None:
                    payload["motion_profile"]=motion_profile
                    if automatic and "feedback_peak_pps" in motion_profile:
                        payload["feedback_confirmed"]=True
                    self.request("START_SESSION_SIGNAL" if extended else "START_SESSION_MOVE",payload,sender)
                else:
                    self.request("START_SIGNAL",payload,sender)
            elif hold_profile is not None:
                if automatic:
                    payload["hold_guard"]=hold_profile["hold_guard"]
                payload["hold_profile"] = hold_profile
                self.request("START_SESSION_HOLD",payload,sender)
            else:
                self.request("START_RUN",payload,sender)
        except (OSError,ValueError,KeyError,TypeError,Conflict) as exc:
            self.control.close()
            self.wave.close()
            if isinstance(exc,StartRejected):
                raise
            raise Conflict(f"Cエンジン接続・開始失敗。自動再試行しません。{exc}") from exc
        finally:
            sender.close()

    def request(self, command, payload=None, sender=None):
        rid = uuid.uuid4().hex
        body = json.dumps(dict(version=1,request_id=rid,session_id=self.session,
                               run_id=self.run,command=command,payload=payload or {}),
                          allow_nan=False).encode()
        rights = [] if sender is None else [(socket.SOL_SOCKET,socket.SCM_RIGHTS,array.array("i",[sender.fileno()]))]
        self.control.sendmsg([struct.pack("!I",len(body)),body],rights)
        packet = self.control.recv(65541)
        if len(packet)<=4 or len(packet)>65540 or int.from_bytes(packet[:4],"big")!=len(packet)-4:
            raise ValueError("IPC frame")
        reply = json.loads(packet[4:])
        if not isinstance(reply,dict) or reply.get("version")!=1 or reply.get("request_id")!=rid:
            raise ValueError("IPC response mismatch")
        if reply.get("ok") is not True:
            code=reply.get("code","IPC error")
            if (reply.get("ok") is False and code in CONFIG_REASONS and
                    command in ("START_RUN","START_SESSION_HOLD","START_SIGNAL","START_SESSION_MOVE","START_SESSION_SIGNAL") and
                    reply.get("data",{}).get("exit_code")==-1):
                raise StartRejected(code,command,payload["args"][0])
            raise Conflict(code)
        return reply["data"]

    def read(self, rows):
        with self.wave:
            try:
                while True:
                    packet=self.wave.recv(FRAME.size+1)
                    if not packet:
                        return
                    if len(rows)>=self.maximum:
                        raise ValueError("too many samples")
                    rows.append(decode(packet,len(rows)))
            except (OSError,ValueError):
                self.invalid=True

    def stop(self):
        self.stopping=True

    def poll(self):
        try:
            data=self.request("STOP_RUN" if self.stopping or self.invalid else "HEARTBEAT")
            code=data["exit_code"]
            if type(code) is not int or code < -1:
                raise ValueError("invalid exit code")
            if code==-1:
                return None
            self.first_issue=data.get("first_issue")
        except (OSError,ValueError,KeyError,TypeError,Conflict):
            code=71
        self.control.close()
        return code
