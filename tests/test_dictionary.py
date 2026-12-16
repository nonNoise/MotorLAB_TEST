from types import SimpleNamespace
from motorlab import inventory


def test_dump_dictionary_reads_every_listed_object(monkeypatch):
    listing=b'''SDO 0x1000, "Device type"
  0x1000:00, r-r-r-, uint32, 32 bit, "Device type"
SDO 0x1008, "Device name"
  0x1008:00, r-r-r-, string, 64 bit, "Device name"
SDO 0x6064, "Position actual value"
  0x6064:00, r-r-r-, int32, 32 bit, "Position actual value"
'''
    values={"0x1000":b"0x00020192 131474\n","0x1008":b"LC-EH\n"}
    calls=[]
    def run(cmd,**kw):
        calls.append(cmd[1])
        if cmd[1]=="sdos":
            return SimpleNamespace(returncode=0,stdout=listing,stderr=b"")
        data=values.get(cmd[-2])
        return SimpleNamespace(returncode=0 if data else 1,stdout=data or b"",stderr=b"abort")
    monkeypatch.setattr(inventory,"subprocess",SimpleNamespace(run=run,TimeoutExpired=TimeoutError))
    out=inventory.dump_dictionary("/usr/bin/ethercat",dict(master=0,position=0))
    assert calls==["sdos","upload","upload","upload"]
    assert out["total"]==3 and out["count"]==2 and not out["complete"]
    e={x["address"]:x for x in out["entries"]}
    assert e["1000:00"]["value"]==131474 and e["1008:00"]["value"]=="LC-EH"
    assert e["6064:00"]["raw"] is None and out["errors"]
