"""Generate configuration constants only. The real-time loop never parses JSON."""
import re
import json
from pathlib import Path

from motorlab.models import active_model, fingerprint, model_ids


def header(m):
    comm=m["communication"]
    settings=comm["setup"]
    profile=m["identity"]["profile_id"]["value"]
    if not re.fullmatch(r"[A-Za-z0-9_-]+",profile) or comm["driver"]!="igh_cia402_csp_v1":
        raise ValueError("unreviewed driver")
    ids=model_ids(m)
    lo,hi=m["resolution"]["command_bounds"]["value"]
    defines=dict(VENDOR=ids["vendor_id"],PRODUCT=ids["product_code"],MODEL_REVISION=ids["revision"],
                 COMMAND_MIN=lo,COMMAND_MAX=hi,PERIOD=settings["cycle_ns"]["value"],
                 DC_ASSIGN=settings["dc_assign"]["value"],MODE_INDEX=settings["mode_index"]["value"],
                 DRIVE_MODE=settings["mode"]["value"])
    if any(type(x)!=int or not 0<x<=0xffffffff for x in defines.values()):
        raise ValueError("invalid model constants")
    if hi<lo or hi>2147483647 or defines["DC_ASSIGN"]>65535:
        raise ValueError("model values out of range")
    if defines["PERIOD"]!=1000000 or defines["DRIVE_MODE"]!=8 or defines["MODE_INDEX"]!=0x6060:
        raise ValueError("this adapter requires 1 ms CiA402 CSP")
    lines=["#pragma once",f'#define PROFILE_ID "{profile}"',f'#define MODEL_HASH "{fingerprint(m)}"']
    lines.extend(f"#define {k} {v}U" if k in ("VENDOR","PRODUCT","MODEL_REVISION") else
                 f"#define {k} {v}LL" if k=="PERIOD" else f"#define {k} {v}" for k,v in defines.items())
    optional=json.loads((Path(__file__).resolve().parents[1]/"models/cia402_limits.json").read_text(encoding="utf8"))
    keys=dict.fromkeys([*comm["sdo_objects"],"6064:00",*optional])
    if any(not re.fullmatch(r"[0-9A-Fa-f]{4}:[0-9A-Fa-f]{2}",k) for k in keys):
        raise ValueError("invalid scan address")
    lines+=["#ifdef MODEL_SCAN_TABLE","static const unsigned short scan_table[][2]={"+
            ",".join("{0x"+k[:4]+",0x"+k[-2:]+"}" for k in keys)+"};","#endif",
            "#ifdef MODEL_PDO_TABLES"]
    mapping=comm["pdo_mapping"]["value"]
    if len(mapping)!=2:
        raise ValueError("one RxPDO and one TxPDO required")
    tables=[]
    for p,direction,name in zip(mapping,("RxPdo","TxPdo"),("rx","tx")):
        entries=p["entries"]
        if p["direction"]!=direction or type(p["sm"])!=int or not 0<=p["sm"]<=15 or type(p["index"])!=int or not 0<p["index"]<=65535:
            raise ValueError("invalid PDO")
        for idx,sub,bits in entries:
            if any(type(x)!=int for x in (idx,sub,bits)) or not (0<idx<=65535 and 0<=sub<=255 and bits in (8,16,32,64)):
                raise ValueError("invalid PDO field")
        required=({0x6040:16,0x607a:32} if name=="rx" else
                  {0x603f:16,0x6041:16,0x6064:32,0x606c:32,0x6061:8})
        if any(entries.count([idx,0,bits])!=1 for idx,bits in required.items()):
            raise ValueError("missing required CiA402 fields")
        lines.append("static ec_pdo_entry_info_t "+name+"[]={"+",".join("{%d,%d,%d}"%tuple(e) for e in entries)+"};")
        tables.append("{%d,%d,%s}"%(p["index"],len(entries),name))
    lines.extend(["static ec_pdo_info_t pdos[]={"+",".join(tables)+"};",
                  "static ec_sync_info_t syncs[]={",
                  "{%d,EC_DIR_OUTPUT,1,pdos,EC_WD_ENABLE},"%mapping[0]["sm"],
                  "{%d,EC_DIR_INPUT,1,pdos+1,EC_WD_DISABLE}};"%mapping[1]["sm"],
                  "#endif",""])
    return "\n".join(lines)


if __name__=="__main__":
    path=Path("build/model_config.h")
    path.parent.mkdir(exist_ok=True)
    path.write_text(header(active_model()),encoding="ascii")
