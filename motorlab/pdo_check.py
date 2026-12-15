"""Compare PDO layouts per Sync Manager while preserving every bit offset."""


def rows(mapping):
    if not isinstance(mapping,list) or not mapping:
        raise ValueError("PDOなし")
    result={}
    counts={}
    for p in mapping:
        if not isinstance(p,dict):
            raise ValueError("PDO形式不正")
        sm,index,entries=p.get("sm"),p.get("index"),p.get("entries")
        direction=p.get("direction")
        if (type(sm)!=int or not 0<=sm<=255 or type(index)!=int or not 0<index<=65535
                or not isinstance(direction,str) or direction.lower() not in ("rxpdo","txpdo")
                or not isinstance(entries,list) or not entries):
            raise ValueError("SM・方向・PDO形式不正")
        counts[sm]=counts.get(sm,0)+1
        key=f"SM{sm} PDO{counts[sm]}"
        result[key]=f"{direction[:2].capitalize()}PDO 0x{index:04X}"
        for i,entry in enumerate(entries,1):
            if (not isinstance(entry,list) or len(entry)!=3 or any(type(x)!=int for x in entry)
                    or not 0<=entry[0]<=65535 or not 0<=entry[1]<=255 or not 1<=entry[2]<=255):
                raise ValueError(f"{key} 項目{i} 形式不正")
            result[f"{key} 項目{i}"]=f"0x{entry[0]:04X}:{entry[1]:02X} / {entry[2]} bit"
    return result


def matches(expected,actual):
    try:
        return rows(expected)==rows(actual)
    except ValueError:
        return False


def diagnose(expected,native,cli):
    tables=[]
    for mapping in (expected,native,cli):
        try:
            tables.append(rows(mapping))
        except ValueError as exc:
            tables.append({"読取":str(exc)})
    keys=dict.fromkeys(key for table in tables for key in table)
    diff=[]
    for key in keys:
        a,b,c=(table.get(key,"なし") for table in tables)
        if a!=b or (cli is not None and a!=c):
            diff.append(dict(item=key,expected=a,native=b,cli=c if cli is not None else "未取得"))
    if cli is None:
        diagnosis="CLIでPDOを再取得できません。"
    elif matches(expected,cli):
        diagnosis="CLIはモデルと一致し、Cの読取値と異なります。"
    elif matches(native,cli):
        diagnosis="CとCLIの読取値は同じで、モデルと異なります。"
    else:
        diagnosis="C・CLI・モデルの読取結果が一致しません。"
    return dict(expected=expected,native=native,cli=cli,differences=diff,diagnosis=diagnosis)
