"""Immutable session reports built from verified saved measurements, never UI caches."""
import csv
import hashlib
import json
import re
import threading
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak
from reportlab.graphics.shapes import Drawing, String
from reportlab.graphics.charts.lineplots import LinePlot

from .demo import TESTS
from .runner import write_json, replace_file

FIXTURES = {"none": "無負荷 / アームなし", "symmetric": "左右対称おもり", "single": "右側おもり"}
REPORT_ID = re.compile(r"REPORT-[0-9a-f]{32}\Z")
RUN_ID = re.compile(r"DEMO-[0-9a-f]{32}\Z")
PDF_LOCK = threading.Lock()


def number(value):
    return "算出不可" if value is None else f"{value:.5g}"


def local_time(iso):
    return datetime.fromisoformat(iso).astimezone(timezone(timedelta(hours=9))).strftime("%Y-%m-%d %H:%M:%S JST")


def load_run(root, run_id):
    if not RUN_ID.fullmatch(run_id):
        raise ValueError("不正なrun IDです。")
    folder = Path(root) / run_id
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("storage_status") != "complete":
        raise ValueError(f"保存未完了: {run_id}")
    for name in ("result.json", "samples.csv"):
        actual = hashlib.sha256((folder / name).read_bytes()).hexdigest()
        if actual != manifest.get("sha256", {}).get(name):
            raise ValueError(f"ファイル整合性エラー: {run_id} / {name}")
    result = json.loads((folder / "result.json").read_text(encoding="utf-8"))
    if result["run_id"] != run_id or result["storage_status"] != "complete" or not result["simulated"]:
        raise ValueError("デモ結果の形式が一致しません。")
    if result["quality"]["sample_count"] != manifest["sample_count"]:
        raise ValueError("サンプル件数が一致しません。")
    result["source_sha256"] = manifest["sha256"]
    return result


def create_report(root, run_ids, session_id):
    if not run_ids or len(set(run_ids)) != len(run_ids):
        raise ValueError("レポート対象runが空または重複しています。")
    runs = [load_run(root, run_id) for run_id in run_ids]
    summary = []
    for test in TESTS:
        attempts = [r for r in runs if r["test"]["id"] == test["id"]]
        valid = [r for r in attempts if r["status"] == "MEASURED" and r["quality"]["valid"]]
        selected = valid[-1] if valid else None
        summary.append(dict(test_id=test["id"], name=test["name"], status="MEASURED" if selected else "NOT_MEASURED",
                            attempts=len(attempts), selected_run_id=selected["run_id"] if selected else None,
                            metrics=selected["metrics"] if selected else [], config=selected["config"] if selected else None,
                            unit=test["unit"], fixture=test["fixture"]))
    if not all(row["selected_run_id"] for row in summary):
        raise ValueError("全工程の有効な結果がそろっていません。")
    report_id = "REPORT-" + uuid.uuid4().hex
    report = dict(schema_version=1, report_id=report_id, session_id=session_id,
                  title="モーター特性評価レポート", device_id="TLC57-E / DEMO-001", simulated=True,
                  created_at=datetime.now(timezone.utc).isoformat(), started_at=runs[0]["started_at"],
                  timezone="Asia/Tokyo", planned_tests=len(TESTS), completed_tests=len(summary),
                  total_attempts=len(runs), aborted_attempts=sum(r["status"] == "ABORTED" for r in runs),
                  status="COMPLETE", acceptance="合否基準未設定。測定完了は合格を意味しません。",
                  selection_rule="試験ごとの最後の有効なMEASURED runを一覧・詳細に採用。全試行を履歴に残す。",
                  summary=summary, runs=runs, pdf_available=False, pdf_error=None,
                  limitations=["すべてPythonデモの合成データです。実機測定値・製品保証値ではありません。",
                               "仮想サンプル周期1 ms。実時間のEtherCAT通信性能を示しません。",
                               "現在のデモ6工程が対象です。元仕様の36試験全体を実施したものではありません。"])
    folder = Path(root) / "reports" / report_id
    folder.mkdir(parents=True)
    write_json(folder / "report.json", report)
    return build_pdf(root, report_id)


def get_report(root, report_id):
    if not REPORT_ID.fullmatch(report_id):
        raise ValueError("不正なレポートIDです。")
    return json.loads((Path(root) / "reports" / report_id / "report.json").read_text(encoding="utf-8"))


def build_pdf(root, report_id):
    with PDF_LOCK:
        report = get_report(root, report_id)
        folder = Path(root) / "reports" / report_id
        try:
            # Recheck source files before writing a PDF, including on retry.
            for run in report["runs"]:
                checked = load_run(root, run["run_id"])
                if checked["source_sha256"] != run["source_sha256"]:
                    raise ValueError("レポート作成後に原データが変更されています。")
            render_pdf(report, Path(root), folder / "report.pdf.tmp")
            replace_file(folder / "report.pdf.tmp", folder / "report.pdf")
            report["pdf_available"] = True
            report["pdf_error"] = None
            report["pdf_sha256"] = hashlib.sha256((folder / "report.pdf").read_bytes()).hexdigest()
        except Exception as exc:
            report["pdf_available"] = False
            report["pdf_error"] = f"PDF作成失敗: {exc}"
        write_json(folder / "report.json", report)
        return report


def list_reports(root):
    found = []
    for file in (Path(root) / "reports").glob("REPORT-*/report.json"):
        try:
            r = get_report(root, file.parent.name)
            found.append({key: r[key] for key in ("report_id", "created_at", "completed_tests", "total_attempts", "aborted_attempts", "pdf_available", "device_id")})
        except (OSError, ValueError, KeyError):
            continue
    return sorted(found, key=lambda r: r["created_at"], reverse=True)


def graph(root, run):
    with (root / run["run_id"] / "samples.csv").open(encoding="utf-8", newline="") as f:
        rows = list(csv.reader(f))[1:]
    d = Drawing(483, 215)
    plot = LinePlot()
    plot.x, plot.y, plot.width, plot.height = 55, 35, 410, 155
    plot.data = [list((float(r[1]), float(r[col])) for r in rows) for col in (2, 3)]
    plot.lines[0].strokeColor = colors.HexColor("#d99a43")
    plot.lines[0].strokeDashArray = [4, 3]
    plot.lines[1].strokeColor = colors.HexColor("#167565")
    plot.lines.strokeWidth = 0.9
    for axis in (plot.xValueAxis, plot.yValueAxis):
        axis.labels.fontName = "MotorLabJP"
        axis.labels.fontSize = 7
        axis.strokeColor = colors.HexColor("#c6d5cc")
        axis.gridStrokeColor = colors.HexColor("#e3eae5")
        axis.visibleGrid = True
    plot.xValueAxis.valueMin = 0
    plot.xValueAxis.valueMax = run["config"]["duration_s"]
    d.add(plot)
    for x, y, text, color in [(185, 6, "経過時間 [s]", "#73877b"), (5, 201, run["test"]["unit"], "#73877b"), (305, 201, "指令（破線）", "#b98841"), (385, 201, "フィードバック", "#167565")]:
        d.add(String(x, y, text, fontName="MotorLabJP", fontSize=8, fillColor=colors.HexColor(color)))
    return d


def render_pdf(report, root, destination):
    if "MotorLabJP" not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont("MotorLabJP", str(Path(__file__).parent / "assets" / "NotoSansJP-Regular.ttf")))
    ink = colors.HexColor("#183c3a")
    teal = colors.HexColor("#167565")
    body = ParagraphStyle("body", fontName="MotorLabJP", fontSize=9, leading=15, textColor=ink, wordWrap="CJK")
    small = ParagraphStyle("small", parent=body, fontSize=7.5, leading=12)
    heading = ParagraphStyle("heading", parent=body, fontSize=18, leading=27, spaceAfter=14)
    sub = ParagraphStyle("sub", parent=body, fontSize=11, leading=18, spaceAfter=8, spaceBefore=8)

    def p(text, style=body):
        return Paragraph(escape(str(text)).replace("\n", "<br/>"), style)

    def table(rows, widths):
        cells = [[p(value, small) for value in row] for row in rows]
        t = Table(cells, colWidths=widths, repeatRows=1, hAlign="LEFT")
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e7efe9")),
                              ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f7f9f6")]),
                              ("LINEBELOW", (0, 0), (-1, 0), .6, colors.HexColor("#bbcec0")),
                              ("VALIGN", (0, 0), (-1, -1), "TOP"),
                              ("LEFTPADDING", (0, 0), (-1, -1), 8), ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                              ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8)]))
        return t

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont("MotorLabJP", 8)
        canvas.setFillColor(teal)
        canvas.drawString(48, 807, "MotorLab_SPEC  /  TEST REPORT")
        canvas.setFillColor(colors.HexColor("#8b763e"))
        canvas.drawRightString(547, 807, "SIMULATED - 実機測定ではありません")
        canvas.setStrokeColor(colors.HexColor("#dce5dc"))
        canvas.line(48, 795, 547, 795)
        canvas.setFillColor(colors.HexColor("#829388"))
        canvas.setFont("MotorLabJP", 7)
        canvas.drawString(48, 28, report["report_id"])
        canvas.drawRightString(547, 28, f"{doc.page}")
        canvas.restoreState()

    story = [p("モーター特性評価レポート", heading), p("試験結果一覧 / デモ計測", sub),
             p(f"個体: {report['device_id']}    作成: {local_time(report['created_at'])}"),
             p(f"工程完了 {report['completed_tests']} / {report['planned_tests']}    全試行 {report['total_attempts']} 件    中断 {report['aborted_attempts']} 件"),
             Spacer(1, 15)]
    rows = [["試験", "状態 / 試行", "主な取得パラメータ"]]
    for row in report["summary"]:
        values = "\n".join(f"{m['label']}: {number(m['value'])} {m['unit']}" for m in row["metrics"])
        rows.append([f"{row['test_id']}  {row['name']}", f"模擬計測済み\n{row['attempts']} 回", values])
    story.extend([table(rows, [140, 75, 284]), Spacer(1, 12), p(report["acceptance"], small), p(report["selection_rule"], small)])
    for text in report["limitations"]:
        story.append(p(text, small))
    for row in report["summary"]:
        run = next(r for r in report["runs"] if r["run_id"] == row["selected_run_id"])
        cfg = run["config"]
        load = "追加おもりなし" if run["test"]["fixture"] == "none" else f"おもり {cfg['mass_g']} g / 個、半径 {cfg['radius_mm']} mm"
        story.extend([PageBreak(), p(f"{row['test_id']}  {row['name']}", heading),
                      p(f"採用run: {run['run_id']}", small), p(f"開始: {local_time(run['started_at'])}  /  模擬計測済み", small),
                      p("試験条件", sub),
                      table([["項目", "記録値"], ["制御 / 指令", f"{run['test']['mode']} / {cfg['target']} {run['test']['unit']}"],
                             ["治具", FIXTURES[run['test']['fixture']] + " / " + load],
                             ["計測時間 / サンプル数", f"{cfg['duration_s']} s / {run['quality']['sample_count']} samples"],
                             ["取得周期 / 確認工程", f"仮想 1 ms / {len(run['confirmations'])} 工程確認済み"]], [145, 354]),
                      p("応答波形（保存CSVの全サンプル）", sub), graph(root, run), p("取得パラメータ", sub)])
        metrics = [["指標", "値", "単位 / 備考"]]
        for m in run["metrics"]:
            metrics.append([m["label"], number(m["value"]), m["unit"] + (f" / {m['reason']}" if m.get("reason") else "")])
        story.extend([table(metrics, [215, 110, 174]), Spacer(1, 12),
                      p("解析: " + run["analysis"]["version"] + " / RMSは取得全区間。立上りは10-90%、整定は指令値±2%に0.3 s連続滞在。定常偏差は終端0.5 s。", small),
                      p("原波形・結果のSHA-256はレポートJSONに保存。算出不能な値はゼロに置き換えていません。", small)])
    if report["total_attempts"] > report["planned_tests"]:
        story.extend([PageBreak(), p("全試行の履歴・再試験", heading), p("中断した試行も省略せず、採用した試行と区別して記録します。", body), Spacer(1, 12)])
        attempts = [["試験 / 開始", "状態", "run / 内容"]]
        selected = {row["selected_run_id"] for row in report["summary"]}
        for run in report["runs"]:
            label = "中断" if run["status"] == "ABORTED" else "採用" if run["run_id"] in selected else "再試験前"
            attempts.append([run["test"]["id"] + "\n" + local_time(run["started_at"]), label, run["run_id"] + "\n" + run["message"]])
        story.append(table(attempts, [145, 50, 304]))
    doc = SimpleDocTemplate(str(destination), pagesize=A4, leftMargin=48, rightMargin=48, topMargin=62, bottomMargin=48,
                            title=report["title"] + " (SIMULATED)", author="MotorLab_SPEC", pageCompression=1)
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
