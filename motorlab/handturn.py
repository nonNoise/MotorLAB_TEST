"""Two read-only CiA 402 snapshots. Never start the C engine or change AL state."""
import os
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone

from .models import asset_folder, field, save_new
from .runner import Conflict


def read_point(report):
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

    def check():
        status=read("6041","uint16")
        if status&0x4f!=0x40 and status&0x6f!=0x21:
            raise Conflict(f"運転許可OFFを確認できません（6041h = 0x{status:04X}）。手回しを中止してください。")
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
