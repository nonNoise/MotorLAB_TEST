"""Rebuild the reviewed adapter model from an actual MotorLab-00 snapshot and LC-EH ESI."""
import hashlib
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

from motorlab.models import field, new_model, ids, save_new


def generate(report, esi):
    if report.get("simulated") is not False or len(report["devices"])!=1:
        raise ValueError("single real scan required")
    device=report["devices"][0].copy()
    raw=report["raw"]
    name=re.search(r"Device name:\s*([^\r\n]+)",raw)[1].strip()
    dc=re.search(r"Distributed clocks:\s*yes,\s*(\d+) bit",raw)
    device.update(name=name,checked_at=report["checked_at"],dc=True if dc else None,
                  dc_bits=int(dc[1]) if dc else None)
    m=new_model(device)
    root=ET.fromstring(esi)
    def num(v):
        return int(v.replace("#x","0x"),0)
    dev=next(d for d in root.findall(".//Devices/Device") if d.findtext("Type")==name)
    attrs=dev.find("Type").attrib
    if ids(device)!=dict(vendor_id=num(root.findtext("Vendor/Id")),product_code=num(attrs["ProductCode"]),
                          revision=num(attrs["RevisionNo"])):
        raise ValueError("ESI identity mismatch")
    def spec(value,unit=None):
        return field(value,unit,"datasheet")
    m["identity"]["manufacturer"]=spec(root.findtext("Vendor/Name"))
    m["identity"]["profile_id"]=field(name.replace("-",""),None,"manual")
    m["data_provenance"].update(scan_file="MotorLab-00.json",source_state=device["state"],source_flag=device["flag"],
        observed_serial=field(num(device["serial"]),"id","scanned"),
        esi="LC-EH_V1.2.xml",esi_sha256=hashlib.sha256(esi).hexdigest(),
        manual="TL57-E 操作手册 §3.5 / 使用手册 §4.1–4.2",vendor_url="https://www.xlichuan.com/product-xq/179.html")
    mapping=[]
    for tag in ("RxPdo","TxPdo"):
        for p in dev.findall(tag):
            if p.get("Sm") is None:
                continue
            entries=[[num(x.findtext("Index")),num(x.findtext("SubIndex")),num(x.findtext("BitLen"))] for x in p.findall("Entry")]
            mapping.append(dict(direction=tag,sm=int(p.get("Sm")),index=num(p.findtext("Index")),entries=entries))
    c=m["communication"]
    c.update(driver="igh_cia402_csp_v1",pdo_mapping=spec(mapping,"SM id, PDO index, entries [index, subindex, bit]"),
             coe=field("Supported protocols: CoE" in raw,None,"scanned"),
             sdo_info=field(False if re.search(r"Enable SDO Info:\s*no",raw) else None,None,"scanned"))
    c["setup"]=dict(dc_assign=spec(num(dev.findtext("Dc/OpMode/AssignActivate")),"mask"),
                    cycle_ns=field(1000000,"ns","manual"),mode_index=spec(0x6060,"index"),mode=spec(8,"mode id"))
    objects={o.findtext("Index").upper():o for o in dev.findall(".//Object") if o.findtext("Index")}
    for index,title,unit,target in [
        ("2301","運転方式 PA_002（1 開ループ / 2 閉ループ）","code","drive_parameters.loop_mode"),
        ("2302","指令分解能 PA_003","pulse/rev","resolution.command_per_rev"),
        ("230C","エンコーダ分解能","counts/rev","resolution.encoder_per_rev"),
        ("2303","最大実効電流","mA","configured_limits.current"),
        ("230D","位置偏差アラーム閾値",None,"configured_limits.following_error"),
        ("2400","CSPリミット警報（0 無効 / 1 有効）","code","drive_parameters.csp_limit_alarm"),
        ("2402","PP/PVリミット時（0 停止 / 1 急停止）","code","drive_parameters.limit_stop"),
        ("2305","閉ループ最大電流比","%","drive_parameters.closed_current"),
        ("2306","開ループ最大電流比","%","drive_parameters.open_current"),
        ("230B","指令フィルタ係数",None,"drive_parameters.filter"),
        ("2309","位置決め完了幅",None,"drive_parameters.in_position"),
        ("2300","回転方向","code","drive_parameters.direction")]:
        obj=objects["#X"+index]
        if obj.findtext("Type")!="UINT" or obj.findtext("BitSize")!="16" or "r" not in obj.findtext("Flags/Access"):
            raise ValueError("SDO definition changed "+index)
        section,key=target.split(".")
        m[section].setdefault(key,field(unit=unit))
        c["sdo_objects"][index+":00"]=dict(name=title,esi_name=obj.findtext("Name"),datatype="uint16",
                                            target=target,raw=None,**field(unit=unit))
    for obj,desc,typ,unit in [
        ("6502:00","対応モード","uint32","mask"),("6061:00","現在の制御モード","int8","mode id"),
        ("6081:00","PP 設定速度","uint32","pulse/s"),("6083:00","PP/PV 設定加速度","uint32","pulse/s²"),
        ("6084:00","PP/PV 設定減速度","uint32","pulse/s²")]:
        c["sdo_objects"][obj]=dict(name=desc,datatype=typ,raw=None,**field(unit=unit))
    m["capabilities"].update(modes=spec(["CSP","PP","PV","HM"]),variables=spec(["position","velocity","status","mode","error"]),
                             signals=["Hold","Step","Ramp","Sine","Chirp","Triangle"],tests=["communication","hold","relative_move"])
    m["resolution"]["command_bounds"]=spec([400,51200],"pulse/rev")
    m["resolution"]["encoder_nominal"]=spec(4000,"counts/rev")
    return m


if __name__=="__main__":
    scan,esi,out=map(Path,sys.argv[1:])
    save_new(out,generate(json.loads(scan.read_text(encoding="utf-8-sig")),esi.read_bytes()))
