import asyncio
import json
import os
from datetime import datetime
import re
from contextlib import asynccontextmanager
from pathlib import Path

import plotly
from fastapi import FastAPI, Request, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .runner import DemoRunner, Conflict
from .commissioning import COMMAND_MIN, COMMAND_MAX
from .workbench import WorkbenchRunner
from .demo import TESTS
from .reports import get_report, list_reports, build_pdf, REPORT_ID
from . import loads

ROOT = Path(__file__).resolve().parent.parent
runner = WorkbenchRunner(os.environ.get("MOTORLAB_RESULTS", str(ROOT / "results")))


@asynccontextmanager
async def lifespan(app):
    async def ticks():
        while True:
            await asyncio.to_thread(runner.tick)
            await asyncio.sleep(0.02)
    task = asyncio.create_task(ticks())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    if hasattr(runner,"shutdown"):
        await asyncio.to_thread(runner.shutdown)


app = FastAPI(title="MotorLab SPEC", lifespan=lifespan)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver", *os.environ.get("MOTORLAB_ALLOWED_HOSTS", "").split(",")])


class Config(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    target: float = Field(ge=-5, le=5)
    duration_s: float = Field(ge=2, le=12)
    radius_mm: int = Field(ge=30, le=50)
    mass_g: float = Field(ge=1, le=200)


class HoldSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    staged_hold_limits: bool = False
    fixture_checked: bool
    limits_checked: bool
    pa002: int
    pulses_per_rev: int = Field(ge=COMMAND_MIN, le=COMMAND_MAX)
    max_travel_pulses: int = Field(gt=0, le=2147483647)
    max_velocity_pps: int = Field(gt=0, le=2147483647)
    max_following_pulses: int = Field(gt=0, le=2147483647)


class MotionSettings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    approved: bool
    allow_characterization: bool = False
    move_pulses: int
    max_travel_pulses: int
    max_velocity_pps: int
    max_following_pulses: int
    min_position_pulses: int
    max_position_pulses: int
    max_acceleration_pps2: int


class LoadChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: str = Field(pattern=r"^(none|symmetric|single)$")
    mass_g: float | None = Field(default=None, gt=0, le=1e6)
    radius_mm: float | None = Field(default=None, gt=0, le=1e5)


class Action(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: str
    step: int | None = None
    backend: str | None = None
    config: Config | None = None
    hold: HoldSettings | None = None
    motion: MotionSettings | None = None
    characterize: bool = Field(default=False,strict=True)
    one_rev: bool = Field(default=False,strict=True)
    turn_confirmed: bool = Field(default=False,strict=True)
    speed_only: bool = Field(default=False,strict=True)
    explore: bool = Field(default=False,strict=True)
    sweep_confirmed: bool = Field(default=False,strict=True)
    feedback_rpm: str = Field(default="",pattern=r"^(?:[0-9]{1,8}(?:[.][0-9]{1,6})?)?$")
    min_rpm: str = Field(default="",pattern=r"^(?:[0-9]{1,8}(?:[.][0-9]{1,6})?)?$")
    tests: list[str] | None = None
    level: str | None = Field(default=None,pattern=r"^(fine|standard|coarse)$")
    load: LoadChoice | None = None
    feedback_confirmed: bool = Field(default=False,strict=True)
    fixture_id: str = ""
    fixture_confirmed: bool = Field(default=False,strict=True)
    isolation_confirmed: bool = Field(default=False,strict=True)
    limits_confirmed: bool = Field(default=False,strict=True)
    auto_token: str | None = None
    manual_probe: bool = Field(default=False,strict=True)
    manual_confirmed: bool = Field(default=False,strict=True)
    experiment: dict | None = None
    asset_id: str = Field(default="",pattern=r"^[A-Za-z0-9_-]{0,48}$")
    detailed_scan: bool = Field(default=True,strict=True)  # Accepted for older clients. Always scan.


def client_id(request):
    value = request.headers.get("x-motorlab-client", "")
    if not re.fullmatch(r"[a-zA-Z0-9-]{8,80}", value):
        raise HTTPException(403, "操作画面から接続してください。")
    return value


@app.middleware("http")
async def local_only(request, call_next):
    origin = request.headers.get("origin")
    if origin and origin != str(request.base_url).rstrip("/"):
        return JSONResponse({"detail": "別Originからのアクセスは禁止です。"}, status_code=403)
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    return response


@app.get("/api/state")
def state(request: Request):
    return runner.snapshot(client_id(request))


@app.post("/api/actions/{action}")
def act(action: str, data: Action, request: Request):
    if action == "configure" and data.config is None:
        raise HTTPException(422, "条件を指定してください。")
    try:
        return runner.action(client_id(request), action, data.model_dump())
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(507, "保存先を準備できません: " + str(exc)) from exc


def live_frame(client, run, after, previous):
    # Only called after an inbound browser message. Sending data never renews a lease.
    with runner.lock:
        hw = getattr(runner, "hw", None)
        current = hw.run_id if hw else runner.run_id
        rows = hw.rows if hw else runner.samples
        start = after + 1 if current and current == run else 0
        total = len(rows)
        if start > total:
            start = 0
        batch = rows[start:min(total, start + 512)]
        if hw:
            batch = [[x[0], x[1]/1e9, x[2], x[3], x[2]-x[3]] for x in batch]
        s = runner.snapshot(client)
        key = (s["revision"], ((s.get("automatic") or {}).get("manual_live") or {}).get("count"), runner.state, current, len(runner.acks), s["can_control"],
               s.get("hardware", {}).get("problem"), hw.message if hw else None, s.get("igh", {}).get("available"))
        frame = dict(run=current, start=start, total=total, rows=batch,
                     running=runner.state=="RUNNING", last=rows[total-1] if hw and total else None)
        if key != previous:
            frame["state"] = s
        return frame, key


@app.websocket("/api/live")
async def live(ws: WebSocket):
    scheme = "https" if ws.url.scheme=="wss" else "http"
    if ws.headers.get("origin") != f"{scheme}://{ws.headers.get('host')}":
        await ws.close(code=1008)
        return
    await ws.accept()
    key = client = None
    loop = asyncio.get_running_loop()
    sent = None
    delay = 0
    try:
        while True:
            ack = await asyncio.wait_for(ws.receive_json(), timeout=2)
            if not isinstance(ack, dict) or not isinstance(ack.get("client"), str):
                raise ValueError
            if not re.fullmatch(r"[a-zA-Z0-9-]{8,80}", ack["client"]) or client not in (None, ack["client"]):
                raise ValueError
            client = ack["client"]
            after = ack.get("after", -1)
            if type(after) is not int or after < -1:
                raise ValueError
            received = loop.time()
            if sent is not None:
                await asyncio.sleep(max(0, sent+delay-received))
            frame, key = await asyncio.to_thread(live_frame, client, ack.get("run"), after,
                                                 None if ack.get("refresh") else key)
            frame["rtt_ms"] = round((received-sent)*1000,1) if sent is not None else None
            sent = loop.time()
            await asyncio.wait_for(ws.send_json(frame), timeout=1)
            delay = (0.04 if frame["running"] or frame["start"]+len(frame["rows"])<frame["total"] else 0.2)
    except (WebSocketDisconnect, OSError, asyncio.TimeoutError):
        return
    except ValueError:
        await ws.close(code=1008)


@app.get("/api/series")
def series(request: Request, run_id: str, after: int = -1):
    client_id(request)
    with runner.lock:
        if run_id != runner.run_id:
            raise HTTPException(409, "別のrunです。")
        # 200 Hz display only; full 1 kHz virtual series is saved in CSV.
        rows = [row for row in runner.samples[::5] if row[0] > after]
        return dict(run_id=run_id, rows=rows, source="synthetic", display_decimation=5)


@app.get("/api/turns/{turn_id}")
def turn_file(turn_id: str):
    if re.fullmatch("[0-9a-f]{32}",turn_id):
        for path in runner.root.glob(f"models/*/*/turns/{turn_id}.json"):
            return FileResponse(path,filename=path.name)
    raise HTTPException(404)


@app.get("/api/scans/{scan_id}")
def scan_file(scan_id: str):
    if re.fullmatch("[0-9a-f]{32}",scan_id):
        for path in runner.root.glob(f"models/*/*/scans/{scan_id}.json"):
            return FileResponse(path, filename=path.name)
    raise HTTPException(404)


@app.get("/api/runs/{run_id}/loads.json")
def load_comparison(run_id: str):
    """無負荷・左右対称おもり・片側おもり: this batch next to the latest of the other stages."""
    if not re.fullmatch(r"AUTO-[0-9a-f]{32}", run_id):
        raise HTTPException(404)
    try:
        current = json.loads((runner.root / run_id / "summary.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(404)
    return loads.compare(runner.root, current)


@app.get("/api/runs/{run_id}/load_model.json")
def load_model_file(run_id: str):
    """The three load stages as JSON; built on request for batches saved before it existed."""
    if not re.fullmatch(r"AUTO-[0-9a-f]{32}", run_id):
        raise HTTPException(404)
    file = runner.root / run_id / "load_model.json"
    if not file.is_file():
        try:
            current = json.loads((runner.root / run_id / "summary.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise HTTPException(404)
        if current.get("active"):
            raise HTTPException(404)
        file.write_text(json.dumps(loads.load_model(runner.root, current), ensure_ascii=False, indent=2), encoding="utf-8")
    return FileResponse(file, filename=run_id + "-load_model.json")


@app.get("/api/runs/{run_id}/results.pdf")
def results_pdf(run_id: str):
    """14 結果 as a PDF with graphs; built on request for batches saved before it existed."""
    if not re.fullmatch(r"AUTO-[0-9a-f]{32}", run_id):
        raise HTTPException(404)
    folder = runner.root / run_id
    if not (folder / "summary.json").is_file():
        raise HTTPException(404)
    pdf = folder / "results.pdf"
    if not pdf.is_file() or pdf.stat().st_mtime < max((folder / f).stat().st_mtime for f in ("summary.json", "plots.json")
                                                      if (folder / f).is_file()):
        from .automatic import write_results_pdf
        if not write_results_pdf(folder):
            raise HTTPException(500, "PDFを作成できませんでした。")
    return FileResponse(pdf, media_type="application/pdf", filename=f"MotorLab_{run_id}.pdf")


@app.get("/api/runs/{run_id}/{filename}")
def saved(run_id: str, filename: str):
    if re.fullmatch(r"AUTO-[0-9a-f]{32}",run_id) and filename in (
            "reference.json","handturn.csv","handturn.json","report.html","summary.json","result.json","Preliminary_Model.json","Fixture_Model.json",
            "operating_envelope.json","identified_model.json","validation.json","System_Model.json","motor_model.json","load_model.json","plots.json"):
        file=runner.root/run_id/filename
        if file.is_file():
            if filename=="report.html":
                return FileResponse(file,media_type="text/html",headers={"Content-Security-Policy":
                    "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'"})
            return FileResponse(file,filename=run_id+"-"+filename)
    if not re.fullmatch(r"(?:DEMO|IGH)-[0-9a-f]{32}", run_id) or filename not in ("samples.csv", "stop_trace.csv", "result.json", "manifest.json", "merged_model.json", "identified_model.json"):
        raise HTTPException(404)
    file = runner.root / run_id / filename
    if not file.is_file():
        raise HTTPException(404)
    return FileResponse(file, filename=filename)


@app.get("/api/auto-results")
def auto_results():
    """Saved AUTO batches, newest first, for reopening their 14 page."""
    out = []
    folders = sorted(runner.root.glob("AUTO-*/summary.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    for path in folders[:100]:
        if not re.fullmatch(r"AUTO-[0-9a-f]{32}", path.parent.name):
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if data.get("active"):
            continue
        out.append(dict(id=path.parent.name, saved_at=datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds"),
                        completed=data.get("completed"), message=data.get("message"),
                        identification=data.get("identification"), level=data.get("level"),
                        runs=data.get("batch_runs"), tests=len(data.get("tests") or []),
                        has_model=(path.parent / "motor_model.json").is_file(),
                        simulated=bool(data.get("simulated"))))
    return out


@app.get("/vendor/plotly.min.js")
def chart_library():
    return FileResponse(Path(plotly.__file__).parent / "package_data" / "plotly.min.js", media_type="application/javascript")


@app.get("/api/reports")
def report_list():
    return list_reports(runner.root)


def checked_report(report_id):
    try:
        return get_report(runner.root, report_id)
    except (ValueError, OSError):
        raise HTTPException(404, "レポートが見つかりません。")


@app.get("/api/reports/{report_id}/report.json")
def report_json(report_id: str):
    return checked_report(report_id)


@app.get("/api/reports/{report_id}/report.pdf")
def report_pdf(report_id: str):
    report = checked_report(report_id)
    if not report["pdf_available"]:
        raise HTTPException(409, report["pdf_error"] or "PDFの準備が完了していません。")
    return FileResponse(runner.root / "reports" / report_id / "report.pdf", media_type="application/pdf", filename=f"MotorLab_{report_id}.pdf")


@app.post("/api/reports/{report_id}/pdf")
def retry_pdf(report_id: str, request: Request):
    client_id(request)
    report = checked_report(report_id)
    # A successful report is immutable; don't overwrite an already published PDF.
    if not report["pdf_available"]:
        report = build_pdf(runner.root, report_id)
    return report


@app.get("/reports")
@app.get("/reports/{report_id}")
def report_page(report_id: str | None = None):
    if report_id is not None:
        checked_report(report_id)
    return FileResponse(ROOT / "motorlab" / "static" / "report.html", media_type="text/html")


@app.get("/hardware")
@app.get("/setup")
@app.get("/summary")
@app.get("/results")
@app.get("/results/{batch_id}")
@app.get("/tests/{test_id}")
def workbench_page(test_id: str | None = None, batch_id: str | None = None):
    if batch_id is not None and not re.fullmatch(r"AUTO-[0-9a-f]{32}", batch_id):
        raise HTTPException(404, "結果が見つかりません。")
    if test_id is not None and test_id not in {test["id"] for test in TESTS}:
        raise HTTPException(404, "試験が見つかりません。")
    return FileResponse(ROOT / "motorlab" / "static" / "index.html", media_type="text/html")


app.mount("/", StaticFiles(directory=ROOT / "motorlab" / "static", html=True), name="ui")
