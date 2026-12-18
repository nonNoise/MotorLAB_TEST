"""AUTO results (the 14 page) as a PDF with its graphs, drawn by reportlab.

Built from the saved summary.json and plots.json, so it works for any
saved batch without a browser."""
import json
import math
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Line, PolyLine, Rect, String, Circle

from . import loads
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle, PageBreak, KeepTogether

FONT = "MotorLabJP"
INK = colors.HexColor("#183c3a")
TEAL = colors.HexColor("#167565")
GRID = colors.HexColor("#e3e8e4")
SERIES = [colors.HexColor(c) for c in ("#167565", "#c8692b", "#4a6fa5", "#8a8f8c")]
GREY = colors.HexColor("#9a9f9c")
SOURCES = {"measured": "計測", "derived": "導出", "identified": "同定", "unknown": "未取得", "none": "検出なし",
           "not_applicable": "該当なし"}
MARK = {"done": "✓", "failed": "△", "skipped": "–", "interrupted": "■"}


def _font():
    if FONT not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(FONT, str(Path(__file__).parent / "assets" / "NotoSansJP-Regular.ttf")))


def _nice(lo, hi, n=5):
    if hi <= lo:
        hi = lo + 1
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = min((s * mag for s in (1, 2, 2.5, 5, 10) if s * mag >= raw), default=10 * mag)
    start = math.floor(lo / step) * step
    ticks, v = [], start
    while v <= hi + step * 1e-6:
        ticks.append(round(v, 10))
        v += step
    return ticks


def _fmt(v):
    if v == 0:
        return "0"
    a = abs(v)
    if a >= 10000 or a < .01:
        return f"{v:.0e}".replace("e+0", "e").replace("e-0", "e-")
    return f"{v:g}"


CHART_W, CHART_H = 180 * mm, 105 * mm  # one chart across the page, two to a page


def chart(title, series, xlabel, ylabel, w=CHART_W, h=CHART_H, logx=False, logy=False, xcats=None):
    """series: dicts with x, y, name, color, dash, marker, bar. xcats: {x: label} for a category axis.
    Text and lines scale with the chart (k = 1 at the old half-width size)."""
    k = min(1.5, max(1., w / (88 * mm)))
    fs = lambda v: v * k
    d = Drawing(w, h)
    d.add(Rect(0, 0, w, h, strokeColor=GRID, fillColor=None, strokeWidth=.6))
    d.add(String(6, h - fs(13), title, fontName=FONT, fontSize=fs(8.5), fillColor=INK))
    names = [s for s in series if s.get("name")]
    legend_w = sum(pdfmetrics.stringWidth(s["name"], FONT, fs(6)) + 17 for s in names)
    legend_y = h - fs(13) if legend_w * k + pdfmetrics.stringWidth(title, FONT, fs(8.5)) + 20 < w else h - fs(25)
    left, right, bottom, top = fs(36), w - 10, fs(32), legend_y - fs(12)
    pts = [(x, y) for s in series for x, y in zip(s["x"], s["y"])
           if x is not None and y is not None and math.isfinite(x) and math.isfinite(y)
           and (not logx or x > 0) and (not logy or y > 0)]
    if not pts:
        d.add(String(w / 2, h / 2, "データなし", fontName=FONT, fontSize=fs(8), fillColor=GREY, textAnchor="middle"))
        return d
    tx = (lambda v: math.log10(v)) if logx else (lambda v: v)
    ty = (lambda v: math.log10(v)) if logy else (lambda v: v)
    xs, ys = [tx(p[0]) for p in pts], [ty(p[1]) for p in pts]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    if any(s.get("bar") for s in series):
        y0 = min(y0, 0)
    pad = (y1 - y0) * .06 or 1
    y0, y1 = y0 - pad, y1 + pad
    if x1 == x0:
        x0, x1 = x0 - 1, x1 + 1
    if xcats:
        xticks = []
        x0, x1 = x0 - .5, x1 + .5
    elif logx:
        xticks = [10 ** k for k in range(math.floor(x0), math.ceil(x1) + 1)]
        x0, x1 = math.log10(xticks[0]), math.log10(xticks[-1])
    else:
        xticks = _nice(x0, x1)
        x0, x1 = min(x0, xticks[0]), max(x1, xticks[-1])
    if logy:
        yticks = [10 ** k for k in range(math.floor(y0), math.ceil(y1) + 1)]
        y0, y1 = math.log10(yticks[0]), math.log10(yticks[-1])
    else:
        yticks = _nice(y0, y1)
        y0, y1 = min(y0, yticks[0]), max(y1, yticks[-1])
    X = lambda v: left + (tx(v) - x0) / (x1 - x0) * (right - left)
    Y = lambda v: bottom + (ty(v) - y0) / (y1 - y0) * (top - bottom)
    for v in xticks:
        if x0 - 1e-9 <= tx(v) <= x1 + 1e-9:
            d.add(Line(X(v), bottom, X(v), top, strokeColor=GRID, strokeWidth=.4))
            d.add(String(X(v), bottom - fs(9), _fmt(v), fontName=FONT, fontSize=fs(6), fillColor=GREY, textAnchor="middle"))
    for v in yticks:
        if y0 - 1e-9 <= ty(v) <= y1 + 1e-9:
            d.add(Line(left, Y(v), right, Y(v), strokeColor=GRID, strokeWidth=.4))
            d.add(String(left - fs(3), Y(v) - fs(2), _fmt(v), fontName=FONT, fontSize=fs(6), fillColor=GREY, textAnchor="end"))
    for v, label in (xcats or {}).items():
        d.add(String(X(v), bottom - fs(9), label, fontName=FONT, fontSize=fs(6.5), fillColor=INK, textAnchor="middle"))
    d.add(Line(left, bottom, right, bottom, strokeColor=GREY, strokeWidth=.6))
    d.add(Line(left, bottom, left, top, strokeColor=GREY, strokeWidth=.6))
    d.add(String((left + right) / 2, fs(4), xlabel, fontName=FONT, fontSize=fs(6.5), fillColor=INK, textAnchor="middle"))
    yl = String(0, 0, ylabel, fontName=FONT, fontSize=fs(6.5), fillColor=INK, textAnchor="middle")
    from reportlab.graphics.shapes import Group
    g = Group(yl)
    g.transform = (0, 1, -1, 0, fs(9), (bottom + top) / 2)
    d.add(g)
    nb = sum(1 for s in series if s.get("bar"))
    bi = 0
    for s in series:
        col = s.get("color", SERIES[0])
        xy = [(X(x), Y(y)) for x, y in zip(s["x"], s["y"])
              if x is not None and y is not None and math.isfinite(x) and math.isfinite(y)
              and (not logx or x > 0) and (not logy or y > 0)]
        if s.get("bar"):
            bw = min(14 * k, (right - left) / max(1, len(s["x"])) / (nb + 1))
            for px, py in xy:
                base = Y(10 ** y0) if logy else Y(max(0, (10 ** y0 if logy else y0)))
                ox = px - nb * bw / 2 + bi * bw
                d.add(Rect(ox, min(base, py), bw, abs(py - base), fillColor=col, strokeColor=None))
            bi += 1
            continue
        if len(xy) > 1 and not s.get("marker_only"):
            pl = PolyLine([c for p in xy for c in p], strokeColor=col, strokeWidth=s.get("width", 1) * k)
            if s.get("dash"):
                pl.strokeDashArray = [2, 1.5]
            d.add(pl)
        if s.get("err"):  # ±1σ bars, same units as y
            for x, y, e in zip(s["x"], s["y"], s["err"]):
                if e and x is not None and y is not None and (not logx or x > 0):
                    d.add(Line(X(x), Y(y - e), X(x), Y(y + e), strokeColor=col, strokeWidth=.7 * k))
                    d.add(Line(X(x) - 2 * k, Y(y - e), X(x) + 2 * k, Y(y - e), strokeColor=col, strokeWidth=.7 * k))
                    d.add(Line(X(x) - 2 * k, Y(y + e), X(x) + 2 * k, Y(y + e), strokeColor=col, strokeWidth=.7 * k))
        if s.get("marker"):
            for px, py in xy:
                d.add(Circle(px, py, 1.4 * k, fillColor=col, strokeColor=None))
    # legend, right-aligned on the title line
    lx = w - 6
    for s in reversed(names):
        tw = pdfmetrics.stringWidth(s["name"], FONT, fs(6))
        lx -= tw
        d.add(String(lx, legend_y, s["name"], fontName=FONT, fontSize=fs(6), fillColor=INK))
        lx -= fs(11)
        line = Line(lx, legend_y + fs(2), lx + fs(8), legend_y + fs(2), strokeColor=s.get("color", SERIES[0]), strokeWidth=1.6)
        if s.get("dash"):
            line.strokeDashArray = [2, 1.5]
        d.add(line)
        lx -= fs(6)
    return d


def charts(p):
    out = []
    steps = p.get("step") or []
    if steps:
        ser = [dict(x=steps[0]["t"], y=steps[0]["cmd"], name="指令", color=GREY)]
        for i, s in enumerate(steps):
            ser.append(dict(x=s["t"], y=s["pos"], name=f'{s["size"]} pulse {"正" if s["dir"] > 0 else "逆"}',
                            color=SERIES[i % 2 if len(steps) <= 2 else i % 3]))
        if steps[0].get("model"):
            ser.append(dict(x=steps[0]["t"], y=steps[0]["model"], name="モデル", color=SERIES[1], dash=True))
        out.append(chart("09 ステップ応答（振幅で正規化）", ser, "時間 (s)", "位置 / 振幅"))
    fr = p.get("freq") or {}
    if fr.get("f"):
        m = fr.get("model") or {}
        rep = fr.get("repeats") or 1
        name = f"実測（{rep}巡の平均 ±1σ）" if rep > 1 else "実測"
        g = [dict(x=fr["f"], y=fr["gain_db"], name=name, color=SERIES[0], marker=True, err=fr.get("gain_std_db"))]
        ph = [dict(x=fr["f"], y=fr["phase"], name=name, color=SERIES[0], marker=True, err=fr.get("phase_std_deg"))]
        if m:
            g.append(dict(x=m["f"], y=m["gain_db"], name="モデル", color=SERIES[1], dash=True))
            ph.append(dict(x=m["f"], y=m["phase"], name="モデル", color=SERIES[1], dash=True))
        bw = fr.get("bandwidth_hz")
        out.append(chart("10 周波数応答・ゲイン" + (f"（帯域 {bw:.3g} Hz）" if bw else ""), g, "周波数 (Hz)", "ゲイン (dB)", logx=True))
        out.append(chart("10 周波数応答・位相", ph, "周波数 (Hz)", "位相 (deg)", logx=True))
    for v in p.get("validate") or []:
        r2 = f'（R² {v["r2"]:.3f}）' if v.get("r2") is not None else ""
        out.append(chart(f'12 独立検証 {v["kind"]}{r2}', [
            dict(x=v["t"], y=v["cmd"], name="指令", color=GREY, width=.6),
            dict(x=v["t"], y=v["pos"], name="実測", color=SERIES[0], width=.8),
            dict(x=v["t"], y=v["model"], name="モデル予測", color=SERIES[1], dash=True, width=.8)], "時間 (s)", "位置 (pulse)"))
    sw = p.get("sweep") or []
    if sw:
        x = [s["rpm"] for s in sw]
        out.append(chart("06 速度スイープ", [
            dict(x=x, y=x, name="指令", color=GREY, dash=True),
            dict(x=x, y=[(s["measured_rpm"][0] and abs(s["measured_rpm"][0])) for s in sw], name="実測 正", color=SERIES[0], marker=True),
            dict(x=x, y=[(s["measured_rpm"][1] and abs(s["measured_rpm"][1])) for s in sw], name="実測 逆", color=SERIES[2], marker=True, marker_only=False)],
            "指令速度 (rpm)", "実測速度 (rpm)", logx=True, logy=True))
        rip = [s.get("ripple_pct") for s in sw]
        if any(r is not None for r in rip):
            out.append(chart("06 速度リップル", [dict(x=x, y=rip, name="リップル", color=SERIES[1], marker=True)],
                             "指令速度 (rpm)", "リップル (%)", logx=True))
    ac = p.get("accel") or []
    if ac:
        x = list(range(len(ac)))
        d = chart("08 加速度限界", [
            dict(x=x, y=[a["max_ok_rev_s2"] for a in ac], name="出せた最大", color=SERIES[0], bar=True),
            dict(x=x, y=[a["first_fail_rev_s2"] for a in ac], name="最初に限界を超えた", color=SERIES[1], bar=True)],
            "速度", "加速度 (rev/s²)", xcats={i: f'{a["rpm"]:.4g} rpm' for i, a in enumerate(ac)})
        out.append(d)
    db = p.get("deadband") or []
    if db:
        x = [d["size"] for d in db]
        out.append(chart("04 分解能・不感帯", [
            dict(x=x, y=x, name="指令どおり", color=GREY, dash=True),
            dict(x=x, y=[d.get("plus") for d in db], name="正", color=SERIES[0], marker=True),
            dict(x=x, y=[None if d.get("minus") is None else -d["minus"] for d in db], name="逆（符号反転）", color=SERIES[2], marker=True)],
            "指令 (pulse)", "実移動 (pulse)"))
    return out


def _short(v):
    if isinstance(v, float):
        return float(f"{v:.4g}")
    if isinstance(v, list):
        return [_short(x) for x in v]
    if isinstance(v, dict):
        return {k: _short(x) for k, x in v.items() if k != "run"}
    return v


def _cell(v):
    """Values for the model table: lists of points point to the graphs and JSON."""
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.6g}"
    if isinstance(v, list) and v and isinstance(v[0], dict) and len(v) > 3:
        return f"{len(v)} 点（グラフ・System_Model.json 参照）"
    if isinstance(v, (list, dict)):
        text = json.dumps(_short(v), ensure_ascii=False)
        return text if len(text) <= 160 else text[:157] + "…"
    return str(v)


def render(folder, destination):
    _font()
    folder = Path(folder)
    a = json.loads((folder / "summary.json").read_text(encoding="utf8"))
    try:
        p = json.loads((folder / "plots.json").read_text(encoding="utf8"))
    except (OSError, ValueError):
        p = None
    body = ParagraphStyle("b", fontName=FONT, fontSize=8.5, leading=13, textColor=INK, wordWrap="CJK")
    small = ParagraphStyle("s", parent=body, fontSize=7, leading=10.5)
    head = ParagraphStyle("h", parent=body, fontSize=15, leading=21, textColor=TEAL)
    sub = ParagraphStyle("u", parent=body, fontSize=10.5, leading=16, spaceBefore=6, spaceAfter=4)
    P = lambda t, s=body: Paragraph(escape(str(t)), s)
    item = lambda k: next((x for x in a.get("system_model") or [] if x.get("key") == k), {})
    def num(k, scale=1, d=3):
        v = item(k).get("value")
        return f"{v * scale:.{d}g}" if isinstance(v, (int, float)) else "—"
    v = (a.get("summaries") or {}).get("validate") or {}
    r2, thr = v.get("min_r2"), v.get("threshold_r2") or .9
    fit = "未検証" if r2 is None else f"R² {r2:.3f}（" + ("良い" if r2 >= max(.95, thr) else "おおむね合う" if r2 >= thr else f"目安 {thr:g} 未満・参考値") + "）"
    rpm = lambda pps: "—" if not pps or not a.get("pulses_per_rev") else f"{pps * 60 / a['pulses_per_rev']:.4g} rpm"
    story = [P("MotorLab 計測結果（14 結果）", head),
             P(f'{a.get("id", folder.name)} ／ 細かさ {a.get("level") or "—"} ／ 最低 {rpm(a.get("min_rpm_pps"))} ／ 最高 {rpm(a.get("max_rpm_pps"))} ／ 走行 {a.get("batch_runs", "—")} 本', small),
             Spacer(1, 6),
             *([P("デモ（模擬軸）の合成データです。実測値ではありません。", sub)] if a.get("simulated") else []),
             P(a.get("message") or "", sub),
             P(f'負荷：{a.get("load_label") or "無負荷"}', body),
             P(f'モデル一致度：{fit}', body),
             P(f'伝達関数：{item("transfer_function").get("value") or "同定モデルなし"}', body),
             Spacer(1, 6)]
    metrics = [("位置制御帯域", num("bandwidth"), "Hz"), ("むだ時間", num("delay", 1000), "ms"),
               ("最高安定速度", num("max_stable_speed", d=4), "rpm"), ("最大加速度", num("max_acceleration"), "rev/s²"),
               ("固有周波数", num("natural_frequency"), "Hz"), ("減衰比", num("damping_ratio"), ""),
               ("検証 R²", num("validation", d=4), ""), ("再現性", num("repeatability"), "pulse")]
    cells = [[Paragraph(f'<font size="6.5" color="#788984">{escape(n)}</font><br/><font size="12">{escape(val)}</font>'
                        f' <font size="6.5" color="#788984">{escape(u)}</font>', body) for n, val, u in metrics[i:i + 4]]
             for i in (0, 4)]
    t = Table(cells, colWidths=[45 * mm] * 4)
    t.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), .5, GRID), ("INNERGRID", (0, 0), (-1, -1), .5, GRID),
                           ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    story += [t, Spacer(1, 8), P("試験の結果（△ は目安に届かなかった試験。値はすべて記録）", sub)]
    keys = ["comm", "hold"] + list(a.get("tests") or [])
    rows = [[P(MARK.get((a.get("status") or {}).get(k), "·"), body),
             Paragraph(f'<b>{escape((a.get("names") or {}).get(k, k))}</b><br/>'
                       f'<font size="6.8">{escape((a.get("briefs") or {}).get(k) or "")}</font>', small)] for k in keys]
    t = Table(rows, colWidths=[7 * mm, 173 * mm])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), .3, GRID),
                           ("TOPPADDING", (0, 0), (-1, -1), 2.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)]))
    story.append(t)
    try:
        cmp = loads.compare(folder.parent, a)
    except Exception:  # noqa: BLE001 - the comparison is optional
        cmp = None
    if cmp and (len(cmp["columns"]) > 1 or cmp["derived"]):
        block = [P("負荷による違い（無負荷 → 左右対称おもり → 片側おもり）", sub)]
        if len(cmp["columns"]) > 1:
            n = len(cmp["columns"])
            rows = [[P("項目", small)] + [P(c["label"], small) for c in cmp["columns"]]]
            rows += [[P(f'{r["name"]} {r["unit"]}'.strip(), small)] + [P("—" if v is None else f"{v:g}", small) for v in r["values"]]
                     for r in cmp["rows"]]
            t = Table(rows, colWidths=[45 * mm] + [135 * mm / n] * n, repeatRows=1)
            t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e7efe9")),
                                   ("LINEBELOW", (0, 0), (-1, -1), .3, GRID)]))
            block.append(t)
        if cmp["derived"]:
            rows = [[P(d["name"], small), P("—" if d["value"] is None else f'{d["value"]:g} {d["unit"]}', small), P(d["note"], small)]
                    for d in cmp["derived"]]
            t = Table(rows, colWidths=[55 * mm, 35 * mm, 90 * mm])
            t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), .3, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
            block += [Spacer(1, 4), t]
        story += [Spacer(1, 6)] + block
    if p:
        dr = charts(p)
        if dr:
            story += [PageBreak(), P("結果グラフ", sub)]
            for i, dw in enumerate(dr):  # one chart per row, two per page
                if i and i % 2 == 0:
                    story.append(PageBreak())
                story += [dw, Spacer(1, 6 * mm)]
    else:
        story.append(P("グラフデータ（plots.json）がないため、グラフは含まれません。", small))
    model = a.get("system_model") or []
    if model:
        rows = [[P("項目", small), P("値", small), P("単位", small), P("出所", small)]]
        for x in model:
            val = _cell(x.get("value"))
            rows.append([P(x.get("name") or x.get("key"), small), P(val, small), P(x.get("unit") or "", small),
                         P("・".join(v for v in (SOURCES.get(x.get("source"), x.get("source") or ""), x.get("detail")) if v), small)])
        t = Table(rows, colWidths=[55 * mm, 60 * mm, 20 * mm, 45 * mm], repeatRows=1)
        t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e7efe9")),
                               ("LINEBELOW", (0, 0), (-1, -1), .3, GRID), ("VALIGN", (0, 0), (-1, -1), "TOP")]))
        story += [PageBreak(), P("システムモデル（計測・導出・同定）", sub), t]

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(FONT, 6.5)
        canvas.setFillColor(GREY)
        canvas.drawString(15 * mm, 8 * mm, f'MotorLab ／ {a.get("id", folder.name)}')
        canvas.drawRightString(A4[0] - 15 * mm, 8 * mm, f"{doc.page}")
        canvas.restoreState()

    doc = SimpleDocTemplate(str(destination), pagesize=A4, leftMargin=15 * mm, rightMargin=15 * mm,
                            topMargin=14 * mm, bottomMargin=15 * mm, title="MotorLab 計測結果", author="MotorLab")
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
