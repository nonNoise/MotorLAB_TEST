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


LABELS = {"ethercat": "EtherCAT", "measured": "計測", "derived": "計測から導出", "identified": "同定・検証済",
          "candidate": "同定（一致度は目安未満・参考）", "unknown": "未取得", "not_derivable": "算出不可", "load_test": "おもり試験から推定",
          "none": "検出なし", "not_applicable": "該当なし"}
STATUS = {"done": "完了", "failed": "完了・目安に届かず", "skipped": "省略", "running": "実行中",
          "interrupted": "中断"}


def shown(v):
    if v is None:
        return "未取得"
    if isinstance(v, float):
        return f"{v:.6g}"
    if isinstance(v, (dict, list)):
        text = json.dumps(v, ensure_ascii=False)
        return text if len(text) <= 200 else text[:197] + "…"
    return str(v)


def fit_text(v):
    """12: how well the model predicts unseen runs, as information, not a gate."""
    if not v or v.get("min_r2") is None:
        return "未検証"
    r2, thr = v["min_r2"], v.get("threshold_r2") or .9
    word = (("良い" if r2 >= .95 else "おおむね合う") if r2 >= thr else f"目安 {thr:g} 未満・参考値")
    return f'R² {r2:.3f}（{word}）'


def finish(root, folder, data):
    write_json(folder / "result.json", data)
    summaries = data.get("summaries") or {}
    ident = summaries.get("ident")
    write_json(folder / "identified_model.json", dict(identification_status=data["identification"], identified_model=ident))
    write_json(folder / "validation.json", dict(status=data["identification"], validation=summaries.get("validate")))
    names = data["names"]
    tests = "".join(f'<tr><td>{escape(names[k])}</td><td>{STATUS.get(data["status"].get(k), "未実施")}</td>'
                    f'<td>{escape((data.get("briefs") or {}).get(k) or shown({a: b for a, b in (summaries.get(k) or {}).items() if not isinstance(b, (list, dict))}))}</td></tr>'
                    for k in ("comm", "hold", *data["tests"]))
    system = "".join(f'<tr><td>{escape(x["name"])}</td><td>{escape(shown(x["value"]))} {escape(x["unit"] or "")}</td>'
                     f'<td>{LABELS.get(x["source"], x["source"])}</td><td>{escape(x["detail"] or "")}</td></tr>'
                     for x in data.get("system_model") or [])
    failures = "".join(f'<li>{escape(f["label"])} ／ {escape(f["reason"])}</li>' for f in data.get("failures") or [])
    rows = []
    for i, x in enumerate(data["history"], 1):
        base = "/api/runs/" + x["run"] + "/"
        sm = x.get("summary") or {}
        rows.append(f'<tr><td>{i}</td><td>{escape(x["label"])}</td><td>{"OK" if x["ok"] else "NG"}</td>'
                    f'<td>{sm.get("span", "")}</td><td>{sm.get("speed", "")}</td><td>{sm.get("error", "")}</td>'
                    f'<td>{escape((x.get("drive_status") or {}).get("label", "未取得"))}</td>'
                    f'<td><a href="{base}samples.csv">CSV</a> · <a href="{base}result.json">JSON</a></td></tr>')
    body = f"""<!doctype html><html lang="ja"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>MotorLab 計測レポート</title>
<style>body{{font:14px/1.7 sans-serif;color:#163c37;margin:4% auto;padding:0 3%;max-width:1050px;overflow-wrap:anywhere}}
h1,a{{color:#167565}}header{{padding:20px;background:#edf6f1}}table{{width:100%;border-collapse:collapse}}
td,th{{padding:9px;border-bottom:1px solid #dbe4de;text-align:left;vertical-align:top}}tr{{break-inside:avoid}}div{{overflow:auto}}
@media print{{body{{font-size:10px}}div{{overflow:visible}}}}</style>
<header>MotorLab　/　EtherCAT　·　{escape(data["id"])}<h1>計測レポート</h1>
{escape(data["model_ref"]["asset"])}　／　{escape((data["fixture"] or dict(name="無負荷"))["name"])}
{"<p><b>デモ（模擬軸）の合成データです。実測値ではありません。</b></p>" if data.get("simulated") else ""}
<p>{escape(data.get("failure_class") or "")} {escape(data["message"])}</p>
<b>モデル一致度　{escape(fit_text(summaries.get("validate")))}</b>　／　{escape((ident or {}).get("transfer_function") or "モデル未同定")}</header>
<h2>試験結果</h2><div><table><thead><tr><th>試験</th><th>判定</th><th>主な値</th></tr></thead><tbody>{tests}</tbody></table></div>
<h2>システムモデル（EtherCAT取得値＋計測からの導出）</h2><div><table><thead><tr><th>項目</th><th>値</th><th>取得元</th><th>根拠</th></tr></thead>
<tbody>{system}</tbody></table></div>
{('<h2>アラーム・目安に届かなかった走行（結果は記録済み）</h2><ul>' + failures + '</ul>') if failures else ''}
<h2>全走行</h2><div><table><thead><tr><th>#</th><th>走行</th><th>完了</th><th>位置幅<br>pulse</th>
<th>速度ピーク<br>pulse/s</th><th>最大偏差<br>pulse</th><th>スレーブ診断</th><th>記録</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>
<p>全試験の詳細は System_Model.json の tests にあります。ブラウザの印刷からPDFに保存できます。</p></html>"""
    tmp = folder / "report.tmp"
    tmp.write_text(body, encoding="utf8")
    tmp.replace(folder / "report.html")
