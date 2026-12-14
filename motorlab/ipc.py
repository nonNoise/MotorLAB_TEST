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


class Engine:
    def __init__(self, session, run, args, backend="igh", hold_profile=None, signal_plan=None):
        self.session = session.removeprefix("SESSION-")
        self.run = run.removeprefix("IGH-")
        self.control = socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.control.settimeout(.3)
        self.wave, sender = socket.socketpair(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.wave.settimeout(25)
        self.stopping = False
        self.invalid = False
        self.maximum=sum(signal_plan[k] for k in ("pre","duration","post")) if signal_plan else 4000
        try:
            self.control.connect(str(endpoint()))
            hello = self.request("HELLO")
            if hello.get("model_hash")!=fingerprint(MODEL):
                raise Conflict("CとPythonのモデルが不一致です。Cを再ビルドしてください。")
            if hello["backend"]!=backend:
                raise Conflict("Cエンジンの種別が一致しません。")
            payload = {"args":args,"confirmed":True}
            if signal_plan is not None:
                payload.update(signal=signal_plan,motion_confirmed=True)
                self.request("START_SIGNAL",payload,sender)
            elif hold_profile is not None:
                payload["hold_profile"] = hold_profile
                self.request("START_SESSION_HOLD",payload,sender)
            else:
                self.request("START_RUN",payload,sender)
        except (OSError,ValueError,KeyError,TypeError,Conflict) as exc:
            self.control.close()
            self.wave.close()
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
            raise Conflict(reply.get("code","IPC error"))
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
        except (OSError,ValueError,KeyError,TypeError,Conflict):
            code=71
        self.control.close()
        return code
