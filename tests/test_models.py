import json
import time
from types import SimpleNamespace

import numpy as np
import pytest

from motorlab.identification import archive, fit_position
from motorlab.inventory import read_details
from motorlab.models import (active_model, asset_folder, convert, field, lookup,
                             new_model, read_model, record_scan)
from scripts.model_header import header

DEVICE=dict(master=0,position=0,vendor_id="0xa79",product_code="0x3000",
            revision="1",serial="0",state="PREOP",flag="+",name="TLC57-E")


def test_sources_and_build():
    m=lookup(DEVICE)
    assert m==active_model()
    assert m["identity"]["vendor_id"]==field(2681,"id","scanned")
    assert m["data_provenance"]["observed_serial"]["value"]==0
    assert m["communication"]["pdo_mapping"]["source"]=="datasheet"
    assert m["resolution"]["command_per_rev"]["value"] is None
    assert all(v["value"] is None for key in ("configured_limits","safety_limits","tested_limits")
               for v in m[key].values())
    assert "#define VENDOR 2681U" in header(m)
    m["communication"]["pdo_mapping"]["value"][0]["entries"]=[]
    with pytest.raises(ValueError):
        header(m)


def test_history(tmp_path):
    refs=[record_scan(tmp_path,DEVICE,label=str(i)) for i in range(10)]
    assert len(set(x["asset"] for x in refs))==10
    ref=record_scan(tmp_path,DEVICE,label="0",details={"configured_limits":{"max_velocity":field(7,"rpm","scanned")}})
    assert ref["scan"]!=refs[0]["scan"]
    assert len(list((asset_folder(tmp_path,ref)/"scans").glob("*.json")))==2
    assert any(x["field"]=="configured_limits.max_velocity" for x in ref["differences"])
    assert record_scan(tmp_path,DEVICE)["asset"]!=record_scan(tmp_path,DEVICE)["asset"]
    with pytest.raises(ValueError):
        record_scan(tmp_path,DEVICE,label="../escape")


@pytest.mark.parametrize("bus",["can","ethercat"])
def test_unregistered(tmp_path,bus):
    device=DEVICE|dict(revision=99)
    r=record_scan(tmp_path,device,bus=bus)
    assert not r["known"] and not r["tests"]
    m=read_model(next(tmp_path.rglob("*_Model.json")))
    assert m["communication"]["bus"]==bus and m["identity"]["revision"]["value"]==99
    assert m["schema"]==active_model()["schema"]


def test_details_read_only(monkeypatch):
    def run(args,**kwargs):
        assert args[1] in ("pdos","upload")
        data=(b"SM2: x\n RxPDO 0x1600\n PDO entry 0x6040:00, 16 bit" if args[1]=="pdos"
              else b"0x0010 16\n")
        return SimpleNamespace(returncode=0,stdout=data)
    monkeypatch.setattr("motorlab.inventory.subprocess.run",run)
    m=active_model()
    m["communication"]["sdo_objects"]["2001:01"]=dict(datatype=None,**field())
    c=read_details("tool",DEVICE.copy(),m,time.monotonic()+5)["communication"]
    assert c["pdo_mapping"]["value"][0]["entries"]==[[0x6040,0,16]]
    assert c["sdo_objects"]["6081:00"]["value"]==16
    raw=c["sdo_objects"]["2001:01"]
    assert raw["value"] is None and bytes.fromhex(raw["raw"])==b"0x0010 16\n"


def test_archive(tmp_path):
    r=record_scan(tmp_path,DEVICE,label="A")
    folder=tmp_path/"run"
    archive(tmp_path,folder,active_model(),r,dict(status="MEASURED",run_id="run",started_at="now"),
            [(0,0,5,5,0)],0)
    m=read_model(folder/"merged_model.json")
    assert m["identified_model"]["gain"]["value"] is None
    assert m["tested_limits"]["max_velocity"]==field(0,"pulse/s","measured")
    assert (asset_folder(tmp_path,r)/"runs/run.json").exists()
    assert json.loads((folder/"identified_model.json").read_text(encoding="utf8"))["reference"]==r
    assert convert(convert(200,1000),1000,inverse=True)==pytest.approx(200)


def test_identification():
    result=new_model(DEVICE)["identified_model"]
    u=100*np.sin(np.arange(1200)/12)
    y=np.zeros_like(u)
    for i in range(3,len(y)):
        y[i]=0.8*y[i-1]+0.2*u[i-3]
    rows=[(i,i*1000000,u[i],y[i]) for i in range(len(u))]
    fit_position(rows,result)
    assert result["gain"]["value"]==pytest.approx(1)
    assert result["delay"]["value"]==pytest.approx(0.002)
    assert result["validation"]["value"]["r2"]>0.99
    assert result["resonance"]["value"] is None
    bad=new_model(DEVICE)["identified_model"]
    fit_position(rows[:800]+[(i,t,u,-y) for i,t,u,y in rows[800:]],bad)
    assert bad["gain"]["value"] is None

def test_every_scan_refreshes_settings(monkeypatch,tmp_path):
    from motorlab.inventory import inventory
    from motorlab.hardware import Hardware
    from motorlab.runner import Conflict
    values={"0x2301":2,"0x2302":1000,"0x2303":0,"0x230D":32,"0x607D":-500}
    def read(args,**kwargs):
        assert args[1] in ("pdos","upload")
        if args[-2] not in values:
            return SimpleNamespace(returncode=1,stderr=b"unsupported")
        return SimpleNamespace(returncode=0,stdout=str(values[args[-2]]).encode())
    monkeypatch.setattr("motorlab.inventory.subprocess.run",read)
    report=dict(devices=[DEVICE],executable="mock",exit_code=0)
    def scan():
        return inventory(tmp_path,report,label="A")[0]
    first=scan()
    assert first["settings"]["configured_limits"]["current"]["value"]==0
    assert first["details"]["sdo_objects"]["607D:01"]["raw_number"]==-500
    assert first["details"]["sdo_objects"]["230D:00"]["value"] is None
    assert "safety_limits" not in first["settings"]
    hw=Hardware()
    hw.scanned=first["settings"]
    hw.check_scan(dict(pulses_per_rev=1000))
    with pytest.raises(Conflict):
        hw.check_scan(dict(pulses_per_rev=5000))
    values.update({"0x2301":1,"0x2302":5000})
    second=scan()
    assert second["settings"]["resolution"]["command_per_rev"]["value"]==5000
    hw.scanned=second["settings"]
    with pytest.raises(Conflict):
        hw.check_scan(dict(pulses_per_rev=5000))
    values.clear()
    latest=scan()
    assert not latest["settings"] and latest["read_errors"]
    assert latest["details"]["sdo_objects"]["2302:00"]["value"] is None
    assert len({first["scan"],second["scan"],latest["scan"]})==3


def test_unregistered_cia402_uses_only_standard_candidates(monkeypatch):
    calls=[]
    def run(args,**kwargs):
        calls.append(args[-2])
        return SimpleNamespace(returncode=0,stdout=b"0x00000192 402" if args[-2]=="0x1000" else b"0")
    monkeypatch.setattr("motorlab.inventory.subprocess.run",run)
    read_details("tool",DEVICE|dict(coe=True),None,time.monotonic()+5)
    assert "0x607D" in calls and "0x2302" not in calls


def test_scan_does_not_inherit_old_measurements(tmp_path,monkeypatch):
    model=active_model()
    model["resolution"]["command_per_rev"]=field(5000,"pulse/rev","scanned")
    model["tested_limits"]["max_velocity"]=field(987,"rpm","measured")
    model["identified_model"]["gain"]=field(2,"1","identified")
    model["communication"]["sdo_objects"]["2302:00"].update(raw_number=5000,raw="old")
    monkeypatch.setattr("motorlab.models.lookup",lambda *args:model)
    ref=record_scan(tmp_path,DEVICE|dict(serial="123"))
    path=asset_folder(tmp_path,ref)/"scans"/(ref["scan"]+".json")
    m=json.loads(path.read_text(encoding="utf8"))["model"]
    assert m["resolution"]["command_per_rev"]["value"] is None
    assert m["tested_limits"]["max_velocity"]["value"] is None
    assert m["identified_model"]["gain"]["value"] is None
    assert "raw_number" not in m["communication"]["sdo_objects"]["2302:00"]
    assert m["communication"]["dc_supported"]["value"] is None
    assert m["data_provenance"]["observed_serial"]["value"]==123
    assert m["data_provenance"]["source_flag"]=="+"
    assert model["resolution"]["command_per_rev"]["value"]==5000


def test_native_inventory_without_dictionary(monkeypatch,tmp_path):
    from motorlab import inventory
    from motorlab.models import fingerprint
    m=active_model()
    scanner=tmp_path/"motorlab-scan"
    scanner.touch()
    monkeypatch.setattr(inventory,"SCANNER",scanner)
    data=dict(model_hash=fingerprint(m),serial=0,pdo_mapping=m["communication"]["pdo_mapping"]["value"],
              objects={"2302:00":{"hex":"1027"},"230C:00":{"hex":"a00f"},
                       "6064:00":{"hex":"feffffff"},"6080:00":{"abort":0x06020000}})
    def invoke(args,**kw):
        assert args==[str(scanner)]
        return SimpleNamespace(returncode=0,stdout=json.dumps(data).encode())
    monkeypatch.setattr(inventory.subprocess,"run",invoke)
    dev=dict(DEVICE,sdo_info=False,coe=True)
    details=read_details(str(tmp_path/"ethercat"),dev,m,time.monotonic()+5)
    assert details["resolution"]["command_per_rev"]["value"]==10000
    assert details["resolution"]["encoder_per_rev"]["value"]==4000
    comm=details["communication"]
    assert comm["reader"]=="IgH C" and comm["sdo_objects"]["6064:00"]["value"]==-2
    assert comm["sdo_objects"]["6080:00"]["value"] is None
    assert any("06020000" in msg for msg in dev["read_errors"])
    # PREOP can expose a compact layout with 8-bit padding on both SMs.
    data["pdo_mapping"]=[dict(direction="RxPdo",sm=2,index=0x1600,entries=[
        [0x6040,0,16],[0x607a,0,32],[0x60ff,0,32],[0x6060,0,8],[0,0,8]]),
        dict(direction="TxPdo",sm=3,index=0x1a00,entries=[
        [0x6041,0,16],[0x6064,0,32],[0x606c,0,32],[0x6061,0,8],[0,0,8]])]
    report=dict(ok=True,devices=[dev],exit_code=0,executable=str(tmp_path/"ethercat"))
    ref,=inventory.inventory(tmp_path,report)
    assert report["ok"] and "pdo_check" not in report
    assert ref["details"]["pdo_mapping"]["value"]==data["pdo_mapping"]
    assert all(d["field"]!="communication.pdo_mapping" for d in ref["differences"])
    path=asset_folder(tmp_path,ref)/"scans"/ref["scan"]/ref["model_file"]
    assert json.loads(path.read_text(encoding="utf8"))["communication"]["pdo_mapping"]["value"]==data["pdo_mapping"]
    assert inventory.inventory(tmp_path,report,verify=ref)==[ref]
    data["pdo_mapping"]=[]
    assert inventory.inventory(tmp_path,report)==[]
    assert report["code"]=="SCAN" and "PDO" in report["message"]
    assert "01へ" not in report["hint"]
