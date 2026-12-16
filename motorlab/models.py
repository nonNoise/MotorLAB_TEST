"""Transport-neutral model records. Only installed, reviewed models can run."""
import hashlib
import json
import re
import uuid
from copy import deepcopy
from pathlib import Path

MODELS = Path(__file__).resolve().parent.parent / "models"
KEYS = ("vendor_id", "product_code", "revision")
SOURCES = ("scanned","datasheet","measured","calculated","identified","manual","unknown")


def field(value=None, unit=None, source="unknown", **extra):
    if source not in SOURCES or (value is not None and source=="unknown"):
        raise ValueError("invalid provenance")
    return dict(value=value,unit=unit,source=source if value is not None else "unknown",**extra)


def empty(names):
    return {k:field() for k in names.split()}


def number(v):
    return int(str(v),0)


def ids(device):
    return {k:number(device[k]) for k in KEYS}


def model_ids(model):
    return {k:model["identity"][k]["value"] for k in KEYS}


def supported_tests(model):
    comm=model["communication"]
    caps=model["capabilities"]
    if (comm["driver"]!="igh_cia402_csp_v1" or comm["bus"]!="ethercat" or
            comm["dc_supported"]["value"] is not True or
            "CSP" not in (caps["modes"]["value"] or []) or
            not {"position","velocity","status","mode","error"}.issubset(caps["variables"]["value"] or [])):
        return []
    result=[]
    for test in ("communication","hold","relative_move"):
        if test not in caps["tests"]:
            break
        result.append(test)
    return result


def model_key(device, bus):
    if bus not in ("ethercat","can") or not all(0<=x<=0xffffffff for x in ids(device).values()):
        raise ValueError("invalid identity")
    return bus+"-"+ "-".join(f"{v:08x}" for v in ids(device).values())


def new_model(device, bus="ethercat"):
    if bus not in ("ethercat","can"):
        raise ValueError("unsupported bus")
    name=device.get("name")
    identity={k:field(v,"id","scanned") for k,v in ids(device).items()}
    identity.update(name=field(name,None,"scanned"),manufacturer=field(),serial=field())
    limits="max_velocity max_acceleration max_deceleration min_position max_position current torque following_error"
    return dict(
        schema="motorlab.model.v1",key=model_key(device,bus),identity=identity,
        communication=dict(bus=bus,driver=None,pdo_mapping=field(),dc_supported=field(device.get("dc"),None,"scanned"),
                           dc_bits=field(device.get("dc_bits"),"bit","scanned"),
                           coe=field(device.get("coe"),None,"scanned"),
                           sdo_info=field(device.get("sdo_info"),None,"scanned"),sdo_objects={},setup={}),
        capabilities=dict(modes=field(),variables=field(),tests=[]),
        resolution=empty("command_per_rev encoder_per_rev"),
        nominal_limits=empty(limits), configured_limits=empty(limits),
        safety_limits=empty("travel velocity following_error"),tested_limits=empty(limits),
        drive_parameters=empty("current torque filter following_error vendor_specific"),
        physical_parameters=empty("inertia friction resistance inductance torque_constant back_emf"),
        identified_model=empty("gain time_constant delay damping_ratio natural_frequency bandwidth resonance "
                               "max_practical_speed max_practical_acceleration load_dynamics transfer_function discrete_model validation"),
        data_provenance=dict(scan=device.get("checked_at"),policy="null = unknown"))


def read_model(path):
    model=json.loads(Path(path).read_text(encoding="utf-8"))
    if model["schema"]!="motorlab.model.v1" or model_key(model_ids(model),model["communication"]["bus"])!=model["key"]:
        raise ValueError("モデル識別値が一致しません。")
    def validate(item):
        if isinstance(item,dict):
            if "source" in item:
                if ("unit" not in item or "value" not in item or item["source"] not in SOURCES or
                        (item["value"] is None)!=(item["source"]=="unknown")):
                    raise ValueError("invalid model field")
            for child in item.values():
                validate(child)
        elif isinstance(item,list):
            for child in item:
                validate(child)
    validate(model)
    json.dumps(model,allow_nan=False)
    return model


def driver_model(path):
    """Build an empty schema from reviewed transport metadata only."""
    d=json.loads(path.read_text(encoding="utf8"))
    ident=d["identity"]
    m=new_model(ident)
    for key in (*KEYS,"name","manufacturer","profile_id"):
        m["identity"][key]=field(ident[key],"id" if key in KEYS else None,"datasheet")
    comm=m["communication"]
    comm.update(driver=d["driver"],setup=d["setup"],pdo_mapping=d["runtime_pdo"],
                dc_supported=field("dc_assign" in d["setup"],None,"datasheet"))
    for addr,definition in d["sdo"].items():
        entry={k:definition[k] for k in ("name","esi_name","datatype","target") if k in definition}
        unit=definition.get("unit")
        comm["sdo_objects"][addr]=dict(entry,raw=None,**field(unit=unit))
        if "target" in entry:
            section,key=entry["target"].split(".")
            if section not in ("drive_parameters","resolution","configured_limits"):
                raise ValueError("invalid SDO target")
            m[section][key]=field(unit=unit)
    m["capabilities"]=d["capabilities"]
    m["resolution"]["command_bounds"]=d["resolution_bounds"]
    m["data_provenance"].update(d["references"])
    return m


def lookup(device,bus="ethercat"):
    key=model_key(device,bus)
    for path in MODELS.glob("*.driver.json"):
        model=driver_model(path)
        if model["key"]==key:
            return model
    return None


def fingerprint(model):
    return hashlib.sha256(json.dumps(model,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def convert(value, resolution, quantity="position", inverse=False):
    if not isinstance(resolution,int) or isinstance(resolution,bool) or resolution<=0:
        raise ValueError("指令分解能が不明です。")
    factor={"position":360,"velocity":60}[quantity]/resolution
    return value/factor if inverse else value*factor


def differences(base, observed, path=""):
    changes=[]
    if path=="communication.pdo_mapping" or not isinstance(observed,dict):
        return changes
    if "value" in observed and "source" in observed:
        if observed["value"] is not None and observed["value"]!=base.get("value"):
            changes.append(dict(field=path,base=base.get("value"),actual=observed["value"],
                                unit=observed["unit"],source=observed["source"]))
        return changes
    for key,value in observed.items():
        changes.extend(differences(base.get(key,{}) or {},value,(path+"."+key).strip(".")))
    return changes


def save_new(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open("x",encoding="utf-8") as f:
        json.dump(data,f,ensure_ascii=False,indent=2,allow_nan=False)
        f.write("\n")


def record_scan(root, device, *, bus="ethercat", label="", details=None):
    """Append an immutable snapshot. A serial of zero cannot identify an asset."""
    model=lookup(device,bus)
    known=model is not None
    model=model or new_model(device,bus)
    key=model["key"]
    folder=Path(root)/"models"/key
    serial=number(device["serial"]) if device.get("serial") not in ("",None) else None
    scan=uuid.uuid4().hex
    if label and not re.fullmatch(r"[A-Za-z0-9_-]{1,48}",label):
        raise ValueError("個体IDは英数字・ハイフン・下線で48文字以内です。")
    asset=(f"serial-{serial:08x}" if serial else "unit-"+label if label else "anonymous-"+scan)
    device=dict(device,asset_label=label)
    current=deepcopy(model)
    # A template defines the driver and schema, not the current device's readings.
    for section in ("resolution","nominal_limits","configured_limits","drive_parameters","safety_limits",
                    "tested_limits","identified_model","physical_parameters"):
        for name,item in current[section].items():
            if name=="command_bounds" and section=="resolution":
                continue
            current[section][name]=field(unit=item.get("unit"))
    for k,v in ids(device).items():
        current["identity"][k]=field(v,"id","scanned")
    current["identity"]["name"]=field(device.get("name"),None,"scanned")
    comm=current["communication"]
    # A configured runtime map cannot stand in for the bus observation.
    comm["pdo_mapping"]=field(unit=comm["pdo_mapping"].get("unit"))
    comm.pop("pdo_raw",None)
    for entry in comm["sdo_objects"].values():
        entry.update(value=None,source="unknown",raw=None)
        for attr in ("raw_number","raw_format","raw_source"):
            entry.pop(attr,None)
    current["identity"]["serial"]=field(serial,"id","scanned")
    for k,unit in (("dc",None),("dc_bits","bit"),("coe",None),("sdo_info",None)):
        comm["dc_supported" if k=="dc" else k]=field(device.get(k),unit,"scanned")
    for section,entries in (details or {}).items():
        current[section].update(entries)
    # Keep declared modes separate from the live object 6502h.
    mask=comm["sdo_objects"].get("6502:00",{})
    current["capabilities"]["mode_mask"]=field(
        mask.get("value") if mask.get("source")=="scanned" else None,"mask","scanned",sdo="6502:00")
    current["data_provenance"].pop("scan_file",None)
    current["data_provenance"].update(source_state=device.get("state"),source_flag=device.get("flag"),
                                      observed_serial=current["identity"]["serial"],asset=asset,scan_id=scan,scan=device.get("checked_at"),
                                      template_sha256=fingerprint(model))
    diff=differences(model,current)
    ref=dict(key=key,asset=asset,scan=scan,known=known,tests=supported_tests(current) if known and fingerprint(model)==fingerprint(active_model()) else [],
             differences=diff,template_sha256=fingerprint(model))
    path=folder/asset/"scans"/(scan+".json")
    save_new(path,dict(model=current,device=device,reference=ref))
    name=current["identity"]["name"]["value"] or key
    slug=re.sub(r"[^A-Za-z0-9_-]","_",name)[:64] or "Motor"
    ref["model_file"]=slug+"_Model.json"
    save_new(path.parent/scan/ref["model_file"],current)
    return ref


def asset_folder(root,ref):
    return Path(root)/"models"/ref["key"]/ref["asset"]


def active_model():
    config=json.loads((MODELS/"active.json").read_text(encoding="utf8"))
    return driver_model(MODELS/config["driver"])
