"""Current-run checks for the first small positive CSP move."""
import math


def assess(rows,signal,encoder,noise,issue,complete):
    scale=signal["resolution"]/encoder
    floor=max(1,noise+1,math.floor(scale))
    target=signal["amplitude"]
    start=signal["pre"]
    end=start+signal["duration"]
    # The trip cycle isn't in samples.csv. Keep the post-stop points out of
    # the motion metrics, but include the valid trip input in the peak.
    peak=max((abs(r[4]) for r in rows),default=None)
    if issue and issue.get("valid") and not issue.get("output_check") and type(issue.get("speed")) is int:
        peak=max(peak or 0,abs(issue["speed"]))
    data=dict(target_pulse=target,pulse_per_count=scale,noise_pulse=noise,
              peak_pps=peak,delta_pulse=None,integral_pulse=None,passed=False)
    if (issue and issue.get("valid") and not issue.get("output_check") and
            type(issue.get("speed")) is int and type(issue.get("velocity_limit")) is int
            and abs(issue["speed"])>issue["velocity_limit"]):
        data["speed_trip"]=dict(raw_pps=issue["speed"],limit_pps=issue["velocity_limit"],
                                raw_rpm=issue["speed"]*60/signal["resolution"],
                                limit_rpm=issue["velocity_limit"]*60/signal["resolution"])
    if (not complete and issue and issue.get("reason")==14 and issue.get("valid")
            and not issue.get("output_check") and all(type(issue.get(k)) is int
                for k in ("base","command","position","speed","samples"))):
        cmd=issue["command"]-issue["base"]
        actual=issue["position"]-issue["base"]
        opposite=cmd*actual<0
        summary=(f"初発時の指令変位 {cmd:+d} pulse ／ 実変位 {actual:+d} pulse ／ "
                 f"追従偏差 {cmd-actual:+d} pulse ／ 速度 {issue['speed']:+d} pulse/s")
        if opposite:
            summary+="。指令と実変位の符号が逆です。方向設定と位置波形を確認してください。"
        data["partial"]=dict(command_pulse=cmd,actual_pulse=actual,error_pulse=cmd-actual,
                             speed_pps=issue["speed"],samples=issue["samples"],
                             opposite_sign=opposite,summary=summary)
    def result(reason):
        return dict(data,reason=reason)
    if not complete or len(rows)!=end+signal["post"]:
        if "speed_trip" in data:
            return result("606Chの瞬時速度が上限を超過。最高安定速度は未測定です")
        return result("中断・欠測。03へ進みません")
    if any(not 900000<=b[1]-a[1]<=1100000 for a,b in zip(rows,rows[1:])):
        return result("周期のばらつきで速度照合不可")
    base=rows[0][3]
    if any(r[3]!=base or r[4] for r in rows[:start]):
        return result("移動前に位置または速度が変化")
    final=rows[-1][3]
    delta=final-base
    area=sum(a[4]*(b[1]-a[1]) for a,b in zip(rows,rows[1:]))/1e9
    data.update(delta_pulse=delta,integral_pulse=area)
    if rows[-1][2]-rows[0][2]!=target:
        return result("指令の記録と計画が不一致")
    if any(r[3]!=final or r[4] for r in rows[-100:]):
        return result("終端100点で静止を確認できません")
    if delta<floor or delta>target+noise+1 or any(r[3]<base-noise for r in rows):
        return result("正方向の1カウント相当の応答を確認できません")
    if area<=0 or abs(area-delta)>max(1,scale/2):
        return result("6064h位置差と606Ch速度積分が一致しません")
    data["passed"]=True
    return result("正方向の応答・速度積分・終端静止を確認")
