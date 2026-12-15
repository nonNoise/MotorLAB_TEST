"""Read only this AUTO session's scan and measured runs."""
from html import escape
import json
import re
from .models import asset_folder
from .runner import write_json


def scan_model(root,ref):
    path=asset_folder(root,ref)/"scans"/(ref["scan"]+".json")
    return json.loads(path.read_text(encoding="utf8"))["model"]


def begin(root,folder,data):
    model=scan_model(root,data["model_ref"])
    name=model["identity"]["name"]["value"] or model["key"]
    slug=re.sub(r"[^A-Za-z0-9_-]","_",name)[:64] or "Motor"
    write_json(folder/(slug+"_Model.json"),model)
    write_json(folder/"Fixture_Model.json",dict(fixture=data["fixture"],
        installation_confirmed=data["approval"]["fixture_confirmed"],
        load="registered" if data["fixture"] else "unloaded",scan=data["model_ref"]["scan"]))


def preliminary(folder,data):
    rows=[x for x in data["history"] if int(x["label"][:2])<=11]
    write_json(folder/"Preliminary_Model.json",dict(reference=data["model_ref"],
        manual_result=data.get("manual_result"),minimum=data["minimum"],coarse=data["coarse"],speed_trials=data["speed_trials"],
        best_speed=data["best_speed"],tracking_loss=data["tracking_loss"],
        speed_guard=data["speed_guard"],runs=[x["run"] for x in rows],
        metrics=[x["metrics"] for x in rows],units=dict(step="pulse",start="pulse/s",stable="pulse/s")))


def finish(root,folder,data):
    preliminary(folder,data)
    write_json(folder/"operating_envelope.json",{k:data[k] for k in
        ("minimum","best_speed","tracking_loss","speed_guard","speed_end","motor_max_rpm",
         "measured_peaks","speed_ceiling_rpm","motor_velocity","model_ref","termination")})
    identified=dict(identification_status=data["identification"],identified_model=None)
    validation=None
    if data["identification"] in ("VALIDATED","REJECTED") and data["history"]:
        run=data["history"][-1]["run"]
        identified=json.loads((root/run/"identified_model.json").read_text(encoding="utf8"))
        validation=identified["identified_model"].get("validation")
    write_json(folder/"identified_model.json",identified)
    write_json(folder/"validation.json",dict(status=data["identification"],validation=validation))
    write_json(folder/"result.json",data)
    best=data["best_speed"]
    rpm=f'{best["measured_rpm"]:.5g} rpm' if best else "未確定"
    stats=[]
    for key,label in (("gain","応答ゲイン"),("time_constant","時定数"),("delay","むだ時間"),
                      ("damping_ratio","減衰比"),("natural_frequency","固有周波数"),
                      ("transfer_function","伝達関数")):
        item=(identified["identified_model"] or {}).get(key,{})
        v=item.get("value")
        value="未取得" if v is None else escape(f'{v} {item.get("unit","")}')
        stats.append(f"<tr><td>{label}</td><td>{value}</td></tr>")
    for name,score in ((validation or {}).get("value") or {}).get("comparison",{}).items():
        stats.append(f'<tr><td>{escape(name)}</td><td>R² {score["r2"]:.5f} ／ RMSE {score["rmse"]:.4g} pulse</td></tr>')
    rows=[]
    for i,x in enumerate(data["history"],1):
        base="/api/runs/"+x["run"]+"/"
        rows.append(f'<tr><td>{i}</td><td>{escape(x["label"])}</td><td>{x["summary"]["span"]}</td>'
                    f'<td>{x["summary"]["speed"]}</td><td>{x["summary"]["error"]}</td>'
                    f'<td>{escape(x["analysis"])}</td><td><a href="{base}samples.csv">CSV</a> · '
                    f'<a href="{base}result.json">JSON</a></td></tr>')
    partial=(data["coarse"] or {}).get("partial")
    diagnostic=""
    manual=data.get("manual_result")
    if manual:
        base="/api/runs/"+data["id"]+"/"
        diagnostic=(f'<h2>02A 手回し測定</h2><p>1回転 {manual["turn"]["feedback_per_turn"]["value"]} pulse ／ '
                    f'観測最小変化 {manual["observed_min_delta_pulse"]} pulse ／ '
                    f'観測速度絶対最大 {manual["peak_abs_pps"] or "未観測"} pulse/s ／ {manual["count"]} 点</p>'
                    f'<p>{escape(manual["note"])}</p><a href="{base}handturn.csv">CSV</a> · '
                    f'<a href="{base}handturn.json">解析 JSON</a>')
    if partial:
        base="/api/runs/"+data["coarse"]["run_id"]+"/"
        diagnostic=(f'<h2>02B 中断時の解析（性能評価から除外）</h2><p>{escape(partial["summary"])}</p>'
                    f'<a href="{base}samples.csv">中断前の波形</a> · <a href="{base}result.json">初発記録</a>')
    change=(data["coarse"] or {}).get("first_change")
    if change:
        approx="約" if change["estimated"] else ""
        diagnostic+=(f'<p>02B 最初の指令変化から位置変化まで {approx}{change["elapsed_ms"]:.2f} ms ／ '
                     f'{change["delta_pulse"]} pulse（継続回転は別判定）</p>')
    trials=data["speed_trials"]
    if trials:
        diagnostic+="<h2>段階昇速</h2><table><tr><th>指令 pulse/s</th><th>実測 pulse/s</th><th>偏差 %</th><th>2走確認</th></tr>"
        for t in trials:
            diagnostic+=(f'<tr><td>{t["target_pps"]}</td><td>{t["measured_pps"]:.3f}</td>'
                         f'<td>{t["deviation_pct"]:.2f}</td><td>{"確認済み" if t["confirmed"] else "未確定"}</td></tr>')
        diagnostic+="</table>"
    skipped="".join("<li>"+escape(x)+"</li>" for x in data["skipped"])
    body=f"""<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>MotorLab 計測レポート</title>
<style>body{{font:14px/1.7 sans-serif;color:#163c37;margin:4% auto;padding:0 3%;max-width:1050px;overflow-wrap:anywhere}}
h1,a{{color:#167565}}header{{padding:20px;background:#edf6f1}}table{{width:100%;border-collapse:collapse}}
td,th{{padding:9px;border-bottom:1px solid #dbe4de;text-align:left}}tr{{break-inside:avoid}}div{{overflow:auto}}
@media print{{body{{font-size:10px}}div{{overflow:visible}}}}</style>
<header>MotorLab　/　EtherCAT　·　{escape(data["id"])}<h1>計測レポート</h1>
{escape(data["model_ref"]["asset"])}　／　{escape((data["fixture"] or dict(name="無負荷"))["name"])}
<p>{escape(data["message"])}</p><b>最高安定速度　{rpm}</b>　／　モデル検証　{escape(data["identification"])}
<p>{escape(data["speed_end"] or "速度探索の完了記録なし")}</p></header>
{diagnostic}<h2>閉ループ位置応答</h2><table>{''.join(stats)}</table>
<h2>計測結果</h2><div><table><thead><tr><th>走</th><th>工程</th><th>位置幅<br>pulse</th>
<th>速度ピーク<br>pulse/s</th><th>最大偏差<br>pulse</th><th>判定</th><th>記録</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div><ul>{skipped}</ul>
<p>速度ピークは瞬時値です。モーターの物理的な限界は未確定です。</p>
<p>ブラウザの印刷からPDFに保存できます。</p></html>"""
    tmp=folder/"report.tmp"
    tmp.write_text(body,encoding="utf8")
    tmp.replace(folder/"report.html")
