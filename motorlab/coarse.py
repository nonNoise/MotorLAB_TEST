"""Current-run checks for the first small positive CSP move."""
import math

# Position/velocity-integral agreement for a large move: 100 pulse or 1% of the
# command, whichever is larger (606Ch is an instantaneous, quantized value).
MATCH_PULSES=100
MATCH_RATIO=0.01


def match_tolerance(target,scale):
    return max(1,scale/2,MATCH_PULSES,abs(target)*MATCH_RATIO)


def first_change(rows,issue,noise):
    """Measure from the first recorded command change, excluding stop frames."""
    if len(rows)<2 or any(r[0]!=i or (i and not 900000<=r[1]-rows[i-1][1]<=1100000)
                          for i,r in enumerate(rows)):
        return None
    base=rows[0][3]
    start=next((i for i,r in enumerate(rows) if r[2]!=rows[0][2]),None)
    if start is None or any(abs(r[3]-base)>noise for r in rows[:start]):
        return None
    for i in range(start,len(rows)):
        if abs(rows[i][3]-base)>noise:
            return dict(cycles=i-start,elapsed_ms=(rows[i][1]-rows[start][1])/1e6,
                        estimated=False,delta_pulse=rows[i][3]-base)
    # The first trip input follows the last saved sample. No absolute timestamp
    # is available for it, so report the nominal interval separately.
    if (issue and issue.get("valid") and issue.get("reason")==14 and not issue.get("output_check")
            and issue.get("samples")==len(rows) and issue.get("base")==base
            and type(issue.get("position")) is int and abs(issue["position"]-base)>noise):
        return dict(cycles=len(rows)-start,elapsed_ms=(rows[-1][1]-rows[start][1])/1e6+1,
                    estimated=True,delta_pulse=issue["position"]-base)
    return None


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
    data=dict(first_change=first_change(rows,issue,noise),target_pulse=target,pulse_per_count=scale,noise_pulse=noise,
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
    low=min(r[3]-base for r in rows)
    high=max(r[3]-base for r in rows)
    data.update(min_delta_pulse=low,max_delta_pulse=high)
    if not issue and 0<=delta<floor and high<floor and low>=-math.floor(scale):
        if abs(area-delta)>max(1,scale/2):
            return result("低応答時の位置差と速度積分が一致しません")
        if low<0:
            if delta!=0 or sum(a[3]>=base>b[3] for a,b in zip(rows,rows[1:]))!=1:
                return result("逆方向の応答が反復、または開始位置に戻りません")
            data["weak_response"]="returned"
            return result("逆方向に1カウント以内変動し原位置に復帰。正方向の応答は未確認")
        data["weak_response"]="below_resolution"
        return result("正方向の変位が検出分解能未満")
    if low<-noise:
        return result("逆方向の変位を検出。方向設定と波形を確認してください")
    tolerance=match_tolerance(target,scale)
    if delta<floor or delta>target+max(noise+1,tolerance):
        return result("正方向の1カウント相当の応答を確認できません")
    data["match_tolerance_pulse"]=tolerance
    if area<=0 or abs(area-delta)>tolerance:
        return result(f"6064h位置差と606Ch速度積分が一致しません（許容 {tolerance:g} pulse）")
    data["passed"]=True
    return result("正方向の応答・速度積分・終端静止を確認")
