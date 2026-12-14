import json
import socket
import struct
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

import pytest

from motorlab.ipc import Engine, decode, endpoint
from motorlab.runner import Conflict


def test_frame_contract():
    raw = bytes.fromhex("4d4c4142010001005000000003000000") + struct.pack(
        "<10q", 3, 3000000, -100, -105, -22, 39, 8, 0, 3, 42)
    assert decode(raw, 3)[2:5] == (-100, -105, -22)
    for packet in (raw[:-1], raw+b"x", raw.replace(b"MLAB", b"JUNK"), raw[:4]+b"\x02"+raw[5:]):
        with pytest.raises(ValueError):
            decode(packet, 3)
    with pytest.raises(ValueError):
        decode(raw, 4)


@pytest.mark.skipif(sys.platform!="linux" or not Path("build/mockd").is_file(),
                    reason="run make check on Linux")
def test_linux_daemon(tmp_path,monkeypatch):
    monkeypatch.setenv("MOTORLAB_RUNTIME_DIR",str(tmp_path))
    tmp_path.chmod(0o700)
    monkeypatch.delenv("MOTORLAB_DEVICE_PROFILE",raising=False)
    proc=subprocess.Popen(["build/mockd"],stderr=subprocess.PIPE)
    try:
        for _ in range(100):
            if endpoint().is_socket():
                break
            time.sleep(.01)
        assert endpoint().is_socket()
        with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as client:
            client.settimeout(1)
            client.connect(str(endpoint()))
            client.sendall(b"\x00\x00\x00\x03{}")
            assert json.loads(client.recv(1024)[4:])["code"]=="BAD_REQUEST"
        session=uuid.uuid4().hex
        args=[0,0,*([2147483647]*3)]
        def open_run(run, config=args):
            return Engine(session,run,config,backend="mock")
        with pytest.raises(Conflict,match="CONFIG"):
            open_run(uuid.uuid4().hex,[1,0,10,10,10])
        run=uuid.uuid4().hex
        for stop in (False,True):
            engine=open_run(run)
            rows=[]
            reader=threading.Thread(target=engine.read,args=(rows,),daemon=True)
            reader.start()
            if stop:
                engine.stop()
            for _ in range(500):
                result=engine.poll()
                if result is not None:
                    break
                time.sleep(.01)
            reader.join(2)
            assert result==(10 if stop else 0)
            assert not reader.is_alive() and not engine.invalid
            if not stop:
                assert len(rows)==4000 and rows[-1][0]==3999
            with pytest.raises(Conflict,match="DUPLICATE"):
                open_run(run)
            run=uuid.uuid4().hex
        profile=dict(model="TLC57E",vendor_id=0xa79,product_code=0x3000,revision=1,
                     allow_enable=True,move_pulses=None,staged_hold_limits=True,
                     pulses_per_rev=10000,max_travel_pulses=80,max_velocity_pps=800,max_following_pulses=16)
        def hold(args, p):
            return Engine(session,uuid.uuid4().hex,args,backend="mock",hold_profile=p)
        config=[1,0,10,100,2,500]
        for bad in (profile|dict(allow_enable=False), profile|dict(move_pulses=1),
                    profile|dict(revision=2),profile|dict(max_travel_pulses=800)):
            with pytest.raises(Conflict,match="CONFIG"):
                hold(config,bad)
        with pytest.raises(Conflict,match="CONFIG"):
            hold([2,1,10,100,2],profile)
        with pytest.raises(Conflict,match="CONFIG_HOLD"):
            Engine(session,uuid.uuid4().hex,config,backend="mock",automatic=True,
                   hold_profile=profile|dict(hold_guard=dict(center=None,serial=0)))
        engine=Engine(session,uuid.uuid4().hex,config,backend="mock",automatic=True,
                      hold_profile=profile|dict(hold_guard=dict(center=7,serial=0)))
        rows=[]
        reader=threading.Thread(target=engine.read,args=(rows,),daemon=True)
        reader.start()
        for _ in range(100):
            result=engine.poll()
            if result is not None:
                break
            time.sleep(.01)
        reader.join(2)
        assert result==0 and len(rows)==500 and not engine.invalid
        with pytest.raises(Conflict,match="CONFIG"):
            open_run(uuid.uuid4().hex,config)
        motion=profile|dict(move_pulses=3,serial=0,allow_motion=True,allow_characterization=False,
            min_position_pulses=-80,max_position_pulses=80,max_acceleration_pps2=18)
        plan=dict(shape=1,pre=1000,duration=2000,post=1000,rise=1000,cycles=1,amplitude=3,
                  rate=0,f0_mhz=0,f1_mhz=0,lower=-80,upper=80,accel=18,serial=0,resolution=10000)
        def move(p,s,extended=False):
            return Engine(session,uuid.uuid4().hex,[2,3,80,800,16],backend="mock",
                          motion_profile=p,signal_plan=s,extended=extended)
        for p,s in ((motion|dict(allow_motion=False),plan),(motion,plan|dict(amplitude=4)),
                    (motion,plan|dict(serial=1)),(motion,plan|dict(lower=-81))):
            with pytest.raises(Conflict,match="CONFIG"):
                move(p,s)
        with pytest.raises(Conflict,match="CONFIG"):
            move(motion,plan,True)
        engine=move(motion,plan)
        rows=[]
        reader=threading.Thread(target=engine.read,args=(rows,),daemon=True)
        reader.start()
        for _ in range(500):
            result=engine.poll()
            if result is not None:
                break
            time.sleep(.01)
        reader.join(2)
        assert result==0 and len(rows)==4000 and rows[-1][2]-rows[0][2]==3
        engine=open_run(run)
        engine.control.close()
        engine.wave.settimeout(2)
        assert engine.wave.recv(100)==b""
        engine.wave.close()
        assert proc.poll() is None
    finally:
        proc.terminate()
        _,stderr=proc.communicate(timeout=6)
    logs=stderr.decode("utf-8")
    for marker in ("[IDLE]", "BAD_REQUEST", "[HELLO]", "code=CONFIG", "[START_RUN]",
                   "[MOCK]", "[RECORD]", "WKC=3", "[RESULT] exit=0", "[STOP_RUN]",
                   "[RESULT] exit=10", "DUPLICATE_OR_IO", "[STOP]"):
        assert marker in logs, logs
    assert "HEARTBEAT" not in logs


@pytest.mark.parametrize("cmd,status,refused",[("START_RUN",-1,True),("START_SESSION_HOLD",-1,True),
                                               ("HEARTBEAT",-1,False),("START_RUN",0,False)])
def test_config_ack_only_for_explicit_start_rejection(cmd,status,refused):
    from motorlab.ipc import StartRejected
    class Control:
        def sendmsg(self,buffers,anc):
            self.request=json.loads(buffers[1])
        def recv(self,n):
            body=json.dumps(dict(version=1,request_id=self.request["request_id"],ok=False,
                                 code="CONFIG_NO_PROFILE",data=dict(exit_code=status))).encode()
            return len(body).to_bytes(4,"big")+body
    engine=Engine.__new__(Engine)
    engine.session=engine.run="test"
    engine.control=Control()
    with pytest.raises(Conflict) as exc:
        engine.request(cmd,dict(args=[1]))
    assert isinstance(exc.value,StartRejected)==refused
