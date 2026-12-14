from motorlab.diagnose import explain, saved

LIMITS=dict(max_velocity_pps=12,max_travel_pulses=109,max_following_pulses=3)


def test_feedback_at_stop():
    issue=dict(reason=14,valid=1,mode=8,required_mode=8,position=103,base=100,
               command=103,speed=-20,output_check=False)
    assert "速度 |-20| > 12" in explain(issue,LIMITS)
    assert "モード不一致" in explain(dict(issue,mode=7),LIMITS)
    assert "追従偏差" in explain(dict(issue,speed=12,command=108),LIMITS).split(" ／ ")[0]
    assert "移動量" in explain(dict(issue,position=210),LIMITS).split(" ／ ")[0]


def test_output_is_not_feedback():
    issue=dict(reason=14,valid=1,output_check=True,command=3,proposed=5,acceleration=37,ceiling=36)
    text=explain(issue,LIMITS)
    assert "指令加速度・指令変化" in text and " ／ 速度 " not in text


def test_old_record(tmp_path):
    (tmp_path/"samples.csv").write_text("seq,target_pulse\n0,100\n1,106\n")
    data=dict(session_motion=True,effective_limits=LIMITS,
              first_issue=dict(reason=14,valid=1,samples=2,position=102,speed=0))
    text=saved(tmp_path/"result.json",data)
    assert "旧記録" in text and "追従偏差 4 > 3" in text


def test_report_pre_trip_window(tmp_path):
    rows=["seq,time_ns,position_pulse,velocity_pps"]
    rows.extend(f"{i},{i*1000000},0,0" for i in range(1360,1461))
    (tmp_path/"samples.csv").write_text("\n".join(rows))
    data=dict(effective_limits=LIMITS,first_issue=dict(reason=14,valid=1,output_check=False,
              samples=1461,position=2,base=0,command=3,speed=625))
    result=saved(tmp_path/"result.json",data)
    assert "625 > 12" in result and "100.0 ms" in result and "絶対最大 0" in result


def test_stop_trace():
    rows=[[0,1,2,625,0x1237,15],[1000000,1,2,625,0x1237,2],[2000500,1,2,0,0x231,2]]
    issue=dict(reason=14,valid=1,output_check=False,speed=625,position=2,stop_trace=rows)
    text=explain(issue,LIMITS)
    assert "連続超過 2 周期" in text and "2.001 ms後" in text
    assert "初発位置から最大 0 pulse" in text
    assert "1.250 pulse、同区間の位置差 0 pulse" in text
    rows[1][1]=0
    assert "少なくとも1 周期" in explain(issue,LIMITS)
    rows[1][1]=1
    rows.pop()
    assert "継続時間は未確定" in explain(issue,LIMITS)
