"""Explicit, stopped-machine inventory. Never performs states/download/reg_write."""
import json
import os
import re
import subprocess
import time
from copy import deepcopy

from .models import MODELS, KEYS, field, lookup, record_scan, fingerprint, active_model

SCANNER=MODELS.parent/"build"/"motorlab-scan"
# The demo's simulated axis answers SDO uploads instead of the ethercat CLI.
SIMULATORS={}


def _run(argv,**kw):
    sim=SIMULATORS.get(argv[0])
    return sim.run(argv) if sim else subprocess.run(argv,**kw)


def native_scan(device,model,deadline):
    if (not SCANNER.is_file() or not model or device.get("state")!="PREOP" or
            device.get("flag")!="+" or device.get("coe") is False or
            device["master"]!=0 or device["position"]!=0 or fingerprint(model)!=fingerprint(active_model())):
        return None
    proc=subprocess.run([str(SCANNER)],capture_output=True,timeout=max(.01,deadline-time.monotonic()))
    if proc.returncode:
        reason={1:"Master 0 の権限",2:"機種・PREOP・接続",3:"PDO読取",4:"スキャン中の接続変化",5:"出力"}.get(proc.returncode,"実行環境")
        raise ValueError(f"Cスキャン失敗 exit={proc.returncode} ／ {reason}を確認してください。")
    data=json.loads(proc.stdout)
    if not isinstance(data,dict) or not isinstance(data.get("objects"),dict) or not isinstance(data.get("pdo_mapping"),list):
        raise ValueError("Cスキャンの出力が不完全です。")
    # The PREOP layout is an observation. IgH configures the run layout separately.
    mapping=data["pdo_mapping"]
    if not mapping or any(not isinstance(p,dict) or type(p.get("sm")) is not int or
            type(p.get("index")) is not int or p.get("direction") not in ("RxPdo","TxPdo") or
            not isinstance(p.get("entries"),list) or not p["entries"] or any(
                not isinstance(e,list) or len(e)!=3 or any(type(x) is not int for x in e) or
                not (0<=e[0]<=65535 and 0<=e[1]<=255 and 0<e[2]<=255)
                for e in p["entries"]) for p in mapping):
        raise ValueError("CスキャンのPDOデータが空または不正です。")
    if data["model_hash"]!=fingerprint(model) or data["serial"]!=int(str(device["serial"]),0):
        raise ValueError("Cスキャンの機種定義または個体が一致しません。再ビルドと接続を確認してください。")
    return data



def parse_pdos(raw):
    result=[]
    sm=None
    for line in raw.splitlines():
        if m:=re.search(r"SM(\d+):",line):
            sm=int(m[1])
        elif m:=re.search(r"\b(Rx|Tx)PDO\s+0x([0-9a-fA-F]+)",line,re.I):
            result.append(dict(direction=m[1].capitalize()+"Pdo",sm=sm,index=int(m[2],16),entries=[]))
        elif m:=re.search(r"PDO entry\s+0x([0-9a-f]+):([0-9a-f]+),\s*(\d+)\s*bit",line,re.I):
            if result:
                result[-1]["entries"].append([int(m[1],16),int(m[2],16),int(m[3])])
    return result if result and all(x["entries"] and x["sm"] is not None for x in result) else None


def read_details(tool,device,model,deadline,only=None,*,use_native=True):
    errors=[]
    def read(cmd,*extra):
        remaining=deadline-time.monotonic()
        if remaining<=0:
            errors.append("scan time budget reached")
            return None
        try:
            proc=_run([tool,cmd,"-m",str(device["master"]),"-p",str(device["position"]),*extra],
                                capture_output=True,timeout=min(1.5,remaining),env={**os.environ,"LC_ALL":"C"})
        except (OSError,subprocess.TimeoutExpired) as exc:
            errors.append(str(exc))
            return None
        if proc.returncode:
            errors.append(f"{cmd} {' '.join(extra)}: "+proc.stderr.decode(errors="replace")[:250])
            return None
        return proc.stdout

    comm={}
    details={"communication":comm}
    try:
        native=native_scan(device,model,deadline) if use_native and only is None and os.path.isabs(tool) else None
    except (OSError,ValueError,KeyError,TypeError,subprocess.TimeoutExpired) as exc:
        device["read_errors"]=[str(exc)]
        return details
    if native:
        comm["reader"]="IgH C"
        comm["pdo_mapping"]=field(native["pdo_mapping"],"SM id, PDO index, entries [index, subindex, bit]","scanned")
    raw=read("pdos") if only is None and not native else None
    if raw:
        text=raw.decode(errors="replace")
        comm["pdo_raw"]=field(text,None,"scanned")
        comm["pdo_mapping"]=field(parse_pdos(text),"SM id, PDO index, entries [index, subindex, bit]","scanned")
    objects=deepcopy(model["communication"]["sdo_objects"]) if model else {}
    for entry in objects.values():
        for key in ("raw_number","raw_source","raw_format"):
            entry.pop(key,None)
    if device.get("flag")=="+" and device.get("state") in ("PREOP","SAFEOP","OP") and device.get("coe") is not False:
        cia402=model and model["communication"]["driver"]=="igh_cia402_csp_v1"
        if not cia402 and device.get("coe"):
            profile=read("upload","-t","uint32","0x1000","0x00")
            if profile:
                comm["device_type_raw"]=field(profile.hex(),"hex of CLI stdout","scanned")
                match=re.fullmatch(rb"(?:0x[0-9a-fA-F]+\s+)?(\d+)",profile.strip())
                cia402=bool(match and int(match[1])&0xffff==402)
        if cia402 and model:
            objects.setdefault("6064:00",dict(name="現在位置",datatype="int32",**field(unit="pulse")))
        if cia402:
            optional=json.loads((MODELS/"cia402_limits.json").read_text(encoding="utf8"))
            for key,item in optional.items():
                objects.setdefault(key,item)
        if not objects:
            errors.append("対応するSDO定義がないため設定値を取得できません。")
        for address,entry in objects.items():
            entry.update(value=None,source="unknown",raw=None)
            if only is not None and address not in only:
                continue
            if not re.fullmatch("[a-fA-F0-9]{4}:[a-fA-F0-9]{2}",address):
                continue
            index,sub=address.split(":")
            dtype=entry.get("datatype")
            typed=dtype in {"int8","uint8","int16","uint16","int32","uint32"}
            if typed:
                entry.update(bits=int(dtype.split("int")[1]),signed=dtype.startswith("int"))
            if native:
                obj=native["objects"].get(address.upper(),{})
                if "hex" not in obj:
                    abort=obj.get("abort")
                    entry["abort_code"]=abort
                    errors.append(f"{address} SDO upload abort=0x{abort:08x}" if type(abort) is int else f"{address} SDO未取得")
                    continue
                data=bytes.fromhex(obj["hex"])
                entry.update(raw=obj["hex"],raw_format="hex of EtherCAT little-endian bytes",raw_source="scanned")
                if not typed:
                    continue
                if len(data)*8!=int(dtype.split("int")[1]):
                    errors.append(f"{address} サイズ不一致")
                    continue
                data=str(int.from_bytes(data,"little",signed=dtype.startswith("int"))).encode()
            else:
                data=read("upload","-t",dtype if typed else "octet_string","0x"+index,"0x"+sub)
                if data is None:
                    continue
                entry.update(raw=data.hex(),raw_format="hex of IgH CLI stdout",raw_source="scanned")
            if not typed:
                continue
            text=data.decode(errors="replace").strip()
            match=re.fullmatch(r"(?:0x[0-9a-fA-F]+\s+)?(-?\d+)",text)
            if match:
                n=int(match[1])
                bits=int(dtype.split("int")[1])
                low=0 if dtype.startswith("u") else -(1<<(bits-1))
                if not low<=n<low+(1<<bits):
                    errors.append(f"{address} 型の範囲外")
                    continue
                entry["raw_number"]=n
                if not entry.get("unit"):
                    continue
                entry.update(value=n,source="scanned")
                target=entry.get("target","").split(".")
                if len(target)==2 and target[0] in ("drive_parameters","configured_limits","resolution"):
                    section,key=target
                    if key in model[section] and key!="command_bounds":
                        details.setdefault(section,{})[key]=field(entry["value"],entry["unit"],"scanned",sdo=address)
            else:
                errors.append(f"{address} raw only")
    else:
        errors.append("AL状態・FlagまたはCoE非対応のためSDO読取を省略しました。")
        for entry in objects.values():
            entry.update(value=None,source="unknown",raw=None)
    comm["sdo_objects"]=objects
    device["read_errors"]=errors
    return details


SDO_ENTRY=re.compile(r'\s*0x([0-9a-fA-F]{4}):([0-9a-fA-F]{2}),\s*([rw-]{6}),\s*([^,]+),\s*(\d+)\s*bit,\s*"(.*)"')


def parse_sdos(text):
    """Entries of `ethercat sdos` (SDO Info). Object headers are skipped."""
    entries=[]
    for line in text.splitlines():
        if m:=SDO_ENTRY.match(line):
            entries.append(dict(address=f"{m[1].upper()}:{m[2].upper()}",access=m[3],
                                datatype=m[4].strip(),bits=int(m[5]),name=m[6]))
    return entries


def dump_dictionary(tool,device,budget=120):
    """Read every object the slave lists through SDO Info. Read only."""
    deadline=time.monotonic()+budget
    errors=[]
    def read(*args):
        remaining=deadline-time.monotonic()
        if remaining<=0:
            return None
        try:
            proc=_run([tool,*args[:1],"-m",str(device["master"]),"-p",str(device["position"]),*args[1:]],
                                capture_output=True,timeout=min(2,remaining),env={**os.environ,"LC_ALL":"C"})
        except (OSError,subprocess.TimeoutExpired) as exc:
            errors.append(f"{' '.join(args)}: {exc}")
            return None
        if proc.returncode:
            errors.append(f"{' '.join(args)}: "+proc.stderr.decode(errors="replace")[:200])
            return None
        return proc.stdout
    listing=read("sdos")
    entries=parse_sdos(listing.decode(errors="replace")) if listing else []
    for e in entries:
        index,sub=e["address"].split(":")
        data=read("upload","0x"+index,"0x"+sub)
        e.update(raw=data.hex() if data is not None else None,
                 text=data.decode(errors="replace").strip() if data is not None else None)
        number=re.fullmatch(r"(?:0x[0-9a-fA-F]+\s+)?(-?\d+)",e["text"] or "")
        e["value"]=int(number[1]) if number else e["text"]
    count=sum(e["raw"] is not None for e in entries)
    return dict(total=len(entries),count=count,complete=bool(entries) and count==len(entries),
                status="読取完了" if entries else "SDO Infoの一覧を取得できません",
                read_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"),entries=entries,errors=errors[:50])


def inventory(root,report,label="",*,verify=None):
    refs=[]
    deadline=time.monotonic()+12
    for dev in report.get("devices",[]):
        if not all(k in dev for k in KEYS):
            continue
        device=dict(dev,checked_at=report.get("checked_at"))
        try:
            model=lookup(device)
        except (ValueError,TypeError):
            continue
        details={}
        if report.get("executable") and report.get("exit_code")==0:
            details=read_details(report["executable"],device,model,deadline,use_native=len(report["devices"])==1)
        if details and "sdo_objects" not in details.get("communication",{}):
            report.update(ok=False,code="SCAN",message=" ／ ".join(device["read_errors"]),
                          hint="機器確認を中止しました。停止状態で接続とスキャン結果を確認してください。")
            continue
        tag=label if len(report["devices"])==1 else ""
        # The second read verifies the immutable scan. Avoid a phantom new
        # anonymous device when the exact settings and model still match.
        capabilities={k:device.get(k) for k in ("dc","dc_bits","coe","sdo_info")}
        if verify and len(report["devices"])==1 and model and details and verify.get("bus_capabilities")==capabilities:
            from .models import fingerprint
            if (verify["template_sha256"]==fingerprint(model) and
                    verify["details"]==details.get("communication")):
                refs.append(verify)
                continue
        try:
            ref=record_scan(root,device,label=tag,details=details)
        except (ValueError,KeyError,TypeError) as exc:
            report.update(ok=False,code="MODEL",message=f"モデル登録失敗 {exc}")
            continue
        ref["settings"]={k:v for k,v in details.items() if k!="communication"}
        mode_mask=details.get("communication",{}).get("sdo_objects",{}).get("6502:00",{}).get("value")
        position=details.get("communication",{}).get("sdo_objects",{}).get("6064:00",{})
        if position.get("source")=="scanned" and position.get("unit")=="pulse":
            ref["settings"]["position_pulse"]=position["value"]
        if mode_mask is not None:
            ref["settings"]["mode_mask"]=mode_mask
        ref.update(label=tag,bus_capabilities=capabilities,detailed=bool(details),position=dev["position"],name=device.get("name") or "Unknown",
                   read_errors=device.get("read_errors",[]),details=details.get("communication",{}))
        refs.append(ref)
    return refs
