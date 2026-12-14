"""Read-only reason 14 diagnostics. No EtherCAT or engine connection."""
import csv
import json
import os
from pathlib import Path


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
        check("指令変化",issue["proposed"]-issue["command"],(limits["max_velocity_pps"]+999)//1000,"pulse/周期")
    elif issue.get("valid"):
        mode=issue.get("mode")
        if mode is not None and mode!=issue.get("required_mode"):
            failures.append("モード不一致")
            checks.append(f"モード {mode} ／ 指定 {issue.get('required_mode')}")
        check("速度",issue.get("speed"),limits.get("max_velocity_pps"),"pulse/s")
        pos=issue.get("position")
        if pos is not None and "base" in issue:
            check("移動量",pos-issue["base"],limits.get("max_travel_pulses"),"pulse")
        if pos is not None and "command" in issue:
            check("追従偏差",issue["command"]-pos,limits.get("max_following_pulses"),"pulse")
    title="・".join(failures) if failures else "保存情報だけでは項目を特定できません"
    if "output_check" not in issue:
        title="旧記録からの参考判定（モード・出力判定は未記録） "+title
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
    return explain(issue,data.get("effective_limits"))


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
