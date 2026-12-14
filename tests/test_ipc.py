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
