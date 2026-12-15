"""Read-only CiA 402 snapshots and manual rotation trace. Never start the C engine or change AL state."""
import csv
import threading
import os
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone

from .models import asset_folder, field, save_new
from .runner import Conflict


def reader(report):
    dev=report["devices"][0]
    if not report.get("executable") or dev.get("state") not in ("PREOP","SAFEOP") or dev.get("flag")!="+":
        raise Conflict("手回し測定には PREOP または SAFEOP が必要です。手を離し、機器状態を確認してください。")

    def read(index,datatype):
        cmd=[report["executable"],"upload","-m",str(dev["master"]),"-p",str(dev["position"]),
             "-t",datatype,"0x"+index,"0x00"]
        try:
            proc=subprocess.run(cmd,capture_output=True,timeout=1.2,env={**os.environ,"LC_ALL":"C"})
        except (OSError,subprocess.TimeoutExpired) as exc:
            raise Conflict(f"{index}h 読取に失敗しました。手回しは中止してください。") from exc
        match=re.fullmatch(rb"(?:0x[0-9a-fA-F]+\s+)?(-?\d+)",proc.stdout.strip())
        if proc.returncode or not match:
            raise Conflict(f"{index}h を読めません。手回しを中止してスキャン結果のみ確認してください。")
        n=int(match[1])
        if not (0<=n<=65535 if datatype=="uint16" else -(1<<31)<=n<(1<<31)):
            raise Conflict(f"{index}h の値が範囲外です。")
        return n

    def disabled():
        status=read("6041","uint16")
        if status&0x4f!=0x40 and status&0x6f!=0x21:
            raise Conflict(f"運転許可OFFを確認できません（6041h = 0x{status:04X}）。手回しを中止してください。")
        return status

    return read,disabled


def read_point(report):
    read,disabled=reader(report)

    def check():
        status=disabled()
        if read("606C","int32")!=0:
            raise Conflict("軸が動いています。手を離して静止を確認してください。")
        return status

    check()
    pos=read("6064","int32")
    time.sleep(.1)
    if read("6064","int32")!=pos:
        raise Conflict("位置が変化しています。手を離して静止後に読み直してください。")
    status=check()
    return dict(at=datetime.now(timezone.utc).isoformat(),position=field(pos,"pulse","scanned"),
                status=field(status,"bitmask","scanned"))


def finish(root,ref,start,end):
    delta=end["position"]["value"]-start["position"]["value"]
    if not delta or abs(delta)>=1<<31:
        raise Conflict("位置差がゼロか計数範囲を超えました。手回し測定を終了して機器を確認してください。")
    rev=ref["settings"].get("resolution",{}).get("command_per_rev",{}).get("value")
    rev=rev if rev and rev>0 else None
    difference=abs(delta)-rev if rev else None
    record=dict(id=uuid.uuid4().hex,scan=ref["scan"],asset=ref["asset"],key=ref["key"],
                start=start,end=end,turns=field(1,"motor shaft rev","manual"),
                signed_delta=field(delta,"pulse","calculated"),
                feedback_per_turn=field(abs(delta),"pulse/rev","measured"),
                command_per_rev=field(rev,"pulse/rev","scanned"),
                difference=field(difference,"pulse/rev","calculated"))
    save_new(asset_folder(root,ref)/"turns"/(record["id"]+".json"),record)
    return record


class Trace:
    """One SDO reader, no PDO writes or transitions. Timestamps are host read times."""
    def __init__(self,report,start):
        self.read,self.disabled=reader(report)
        self.start=start
        self.rows=[]
        self.error=None
        self.done=threading.Event()
        self.worker=threading.Thread(target=self.collect,daemon=True)
        self.worker.start()

    def collect(self):
        t0=time.monotonic_ns()
        try:
            while not self.done.is_set():
                if time.monotonic_ns()-t0>120_000_000_000:
                    raise Conflict("手回し測定の時間上限（120秒）です。")
                status=self.disabled()
                pos=self.read("6064","int32")
                pt=time.monotonic_ns()-t0
                speed=self.read("606C","int32")
                vt=time.monotonic_ns()-t0
                self.disabled()
                self.rows.append((pt,pos,vt,speed,status))
                self.done.wait(.02)
        except Exception as exc:
            self.error=str(exc) or "手回し読取失敗"

    def close(self,folder):
        self.done.set()
        self.worker.join()
        with (folder/"handturn.csv").open("w",newline="",encoding="utf8") as out:
            writer=csv.writer(out)
            writer.writerow(["position_time_ns","position_pulse","velocity_time_ns","velocity_pps","statusword"])
            writer.writerows(self.rows)

    def live(self):
        if not self.rows:
            return dict(count=0)
        count=len(self.rows)
        latest=self.rows[max(0,count-100):count]
        _,pos,_,speed,_=latest[-1]
        base=self.start["position"]["value"]
        return dict(count=count,delta=pos-base,speed=speed,
                    points=[[pt/1e9,p-base,vt/1e9,v] for pt,p,vt,v,_ in latest])


def analyze(rows,record,encoder):
    if len(rows)<2:
        raise Conflict("手回しの記録点が不足しています。")
    changes=[abs(b[1]-a[1]) for a,b in zip(rows,rows[1:]) if b[1]!=a[1]]
    speeds=[abs(x[3]) for x in rows if x[3]]
    if not changes:
        raise Conflict("手回し中の位置変化を記録できませんでした。")
    rev=record["command_per_rev"]["value"]
    return dict(method="SDO sequential",turn=record,count=len(rows),
                observed_min_delta_pulse=min(changes),
                pulse_per_count=rev/encoder if rev and encoder else None,
                min_nonzero_pps=min(speeds,default=None),peak_abs_pps=max(speeds,default=None),
                max_interval_ms=max(b[2]-a[2] for a,b in zip(rows,rows[1:]))/1e6,
                note="SDO逐次読取。最小変化は観測値であり分解能は未確定。短い速度ピークを取りこぼす場合があります。")
