"""Read-only reason 14 diagnostics. No EtherCAT or engine connection."""
import csv
import json
import os
from pathlib import Path


TRACE_FIELDS=("elapsed_ns","valid","position_pulse","velocity_pps","statusword","previous_controlword")


def stop_summary(issue,limit):
    rows=issue.get("stop_trace")
    if not rows or not isinstance(rows,list) or not isinstance(limit,int):
        return ""
    if any(not isinstance(row,list) or len(row)!=len(TRACE_FIELDS) or
           any(type(n)!=int for n in row) for row in rows):
        return "停止波形の形式不正"
    if rows[0][0]!=0 or not rows[0][1] or rows[0][3]!=issue.get("speed"):
        return "初発周期の波形が無効・継続判定不可"
    if abs(rows[0][3])<=limit:
        return ""
    n=0
    end=None
    for i,(elapsed,valid,pos,speed,sw,cw) in enumerate(rows):
        if not valid or (i and not 0<elapsed-rows[i-1][0]<2_000_000):
            break
        if abs(speed)<=limit:
            end=f"{elapsed/1e6:.3f} ms後に範囲内を観測"
            break
        n+=1
    comparison=""
    if end:
        # A left-endpoint sum covers the sampled over-limit interval only.
        # It includes the stop response and cannot identify a drive filter.
        area=sum(rows[j][3]*(rows[j+1][0]-rows[j][0]) for j in range(n))/1e9
        delta_during=rows[n][2]-rows[0][2]
        comparison=f" ／ 超過区間の606Ch積分（概算） {area:.3f} pulse、同区間の位置差 {delta_during} pulse"
    prefix="" if end else "少なくとも"
    speeds=[abs(row[3]) for row in rows if row[1]]
    delta=[abs(row[2]-rows[0][2]) for row in rows if row[1]]
    return (f"初発を含む連続超過 {prefix}{n} 周期、{end or '継続時間は未確定'}"
            f"{comparison} ／ 停止処理中の記録範囲で速度絶対最大 {max(speeds)} pulse/s、初発位置から最大 {max(delta)} pulse")


def explain(issue, limits):
    if not limits or issue.get("reason")!=14:
        return ""
    failures=[]
    checks=[]
    def check(name,value,limit,unit):
        if value is None or limit is None:
            return
        bad=abs(value)>limit
        if bad:
            failures.append(name)
        checks.append(f"{name} {value} {'>' if bad else '≤'} {limit} {unit}" if value>=0 else
                      f"{name} |{value}| {'>' if bad else '≤'} {limit} {unit}")

    if issue.get("output_check"):
        acc=issue.get("acceleration")
        if acc is None or abs(acc)>issue["ceiling"]+1e-3:
            failures.append("指令加速度")
            checks.append(f"指令加速度 {acc if acc is not None else '無効'} ／ 上限 {issue['ceiling']} pulse/s²")
        check("指令変化",issue["proposed"]-issue["command"],(limits.get("command_velocity_pps",limits["max_velocity_pps"])+999)//1000,"pulse/周期")
    elif issue.get("valid"):
        mode=issue.get("mode")
        if mode is not None and mode!=issue.get("required_mode"):
            failures.append("モード不一致")
            checks.append(f"モード {mode} ／ 指定 {issue.get('required_mode')}")
        check("速度",issue.get("speed"),issue.get("velocity_limit",limits.get("max_velocity_pps")),"pulse/s")
        pos=issue.get("position")
        if pos is not None and "base" in issue:
            check("移動量",pos-issue["base"],limits.get("max_travel_pulses"),"pulse")
        if pos is not None and "command" in issue:
            check("追従偏差",issue["command"]-pos,limits.get("max_following_pulses"),"pulse")
    title="・".join(failures) if failures else "保存情報だけでは項目を特定できません"
    if "output_check" not in issue:
        title="旧記録からの参考判定（モード・出力判定は未記録） "+title
    summary=stop_summary(issue,issue.get("velocity_limit",limits.get("max_velocity_pps")))
    if summary:
        checks.append(summary)
    return " ／ ".join([title,*checks])


def saved(path,data):
    issue=data["first_issue"].copy()
    if "output_check" not in issue and data.get("session_motion") and issue.get("samples"):
        try:
            with (path.parent/"samples.csv").open(newline="") as f:
                rows=list(csv.DictReader(f))
            if len(rows)==issue["samples"] and int(rows[-1]["seq"])==len(rows)-1:
                issue.update(base=int(rows[0]["target_pulse"]),command=int(rows[-1]["target_pulse"]))
        except (OSError,KeyError,ValueError,TypeError,csv.Error):
            pass
    text=explain(issue,data.get("effective_limits"))
    if not issue.get("valid") or issue.get("output_check") or not issue.get("speed"):
        return text
    try:
        with (path.parent/"samples.csv").open(newline="") as f:
            tail=list(csv.DictReader(f))[-101:]
        if len(tail)==101 and int(tail[-1]["seq"])+1==issue["samples"]:
            dt=(int(tail[-1]["time_ns"])-int(tail[0]["time_ns"]))*1e-9
            delta=int(tail[-1]["position_pulse"])-int(tail[0]["position_pulse"])
            peak=max(abs(int(row["velocity_pps"])) for row in tail)
            if dt>0:
                text+=f" ／ 初発前{dt*1000:.1f} msの位置差 {delta} pulse、区間平均 {delta/dt:.3g} pulse/s、606Ch絶対最大 {peak} pulse/s（初発周期を除く）"
    except (OSError,ValueError,KeyError,TypeError,csv.Error):
        pass
    return text


def main():
    root=Path(os.environ.get("MOTORLAB_RESULTS",Path(__file__).resolve().parents[1]/"results"))
    for path in sorted(root.glob("IGH-*/result.json"),key=lambda p:p.stat().st_mtime,reverse=True):
        try:
            data=json.loads(path.read_text(encoding="utf8"))
            issue=data.get("first_issue") or {}
            if issue.get("reason")==14:
                print(path, data.get("started_at"), data.get("test"), issue.get("samples"),"点")
                print(saved(path,data) or "上限情報なし")
                return
        except (OSError,ValueError,KeyError,TypeError):
            continue
    print("reason=14 の初発記録が見つかりません。",root)


if __name__=="__main__":
    main()
