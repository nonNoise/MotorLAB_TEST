import json
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader

from motorlab.runner import DemoRunner
from motorlab.reports import create_report, get_report, list_reports, build_pdf
from motorlab import server


def act(r, action, **extra):
    return r.action("report-operator", action, dict(revision=r.revision, **extra))


def run(r, abort=False):
    for step in range(4):
        act(r, "confirm", step=step)
    act(r, "start")
    r.started -= 0.4 if abort else r.config["duration_s"]
    if abort:
        act(r, "stop")
    else:
        r.tick()
    return r.run_id


def session(root, retry=False):
    r = DemoRunner(root)
    if retry:
        run(r, abort=True)
        act(r, "retry")
    for i in range(6):
        run(r)
        act(r, "next")
    return r


def test_report_contents_pdf_japanese_and_restart_isolation(tmp_path):
    r = session(tmp_path, retry=True)
    report = r.report
    assert report["pdf_available"], report["pdf_error"]
    assert report["completed_tests"] == 6 and report["total_attempts"] == 7
    assert report["aborted_attempts"] == 1
    assert report["summary"][0]["attempts"] == 2
    assert report["summary"][0]["selected_run_id"] != report["runs"][0]["run_id"]
    assert report["runs"][0]["status"] == "ABORTED"
    folder = tmp_path / "reports" / report["report_id"]
    pdf = PdfReader(folder / "report.pdf")
    assert len(pdf.pages) == 8  # Summary + six details + retry history.
    assert "モーター特性評価レポート" in pdf.pages[0].extract_text()
    for page, expected in zip(pdf.pages[1:7], ["T001", "T005", "T006", "T013", "T014", "T025"]):
        assert expected in page.extract_text()
        assert "取得パラメータ" in page.extract_text()
        assert "SIMULATED" in page.extract_text()
    assert "中断" in pdf.pages[-1].extract_text()
    # The font is embedded, not dependent on the reader's installed CJK fonts.
    font = next(v.get_object() for v in pdf.pages[0]["/Resources"]["/Font"].values() if "/FontDescriptor" in v.get_object())
    assert "/FontFile2" in font["/FontDescriptor"]
    source_run = json.loads((tmp_path / report["summary"][1]["selected_run_id"] / "result.json").read_text(encoding="utf-8"))
    assert report["summary"][1]["metrics"] == source_run["metrics"]
    old_id = report["report_id"]
    act(r, "restart")
    assert not r.history and r.report is None and r.state == "SETUP"
    assert list_reports(tmp_path)[0]["report_id"] == old_id
    assert get_report(tmp_path, old_id)["total_attempts"] == 7


def test_report_rejects_missing_or_changed_sources(tmp_path):
    r = DemoRunner(tmp_path)
    run_id = run(r)
    with pytest.raises(ValueError, match="全工程"):
        create_report(tmp_path, [run_id], "partial-session")
    with pytest.raises(ValueError, match="重複"):
        create_report(tmp_path, [run_id, run_id], "duplicate-session")
    (tmp_path / run_id / "samples.csv").write_text("modified", encoding="utf-8")
    with pytest.raises(ValueError, match="整合性"):
        create_report(tmp_path, [run_id], "corrupt-session")


def test_pdf_failure_keeps_report_and_can_retry(tmp_path):
    with patch("motorlab.reports.render_pdf", side_effect=OSError("disk full")):
        r = session(tmp_path)
    assert r.state == "COMPLETE" and not r.report["pdf_available"]
    report_id = r.report["report_id"]
    assert "disk full" in get_report(tmp_path, report_id)["pdf_error"]
    report = build_pdf(tmp_path, report_id)
    assert report["pdf_available"] and report["pdf_error"] is None
    assert len(list_reports(tmp_path)) == 1


def test_report_api_download_archive_and_bad_id(tmp_path, monkeypatch):
    r = session(tmp_path)
    monkeypatch.setattr(server, "runner", r)
    rid = r.report["report_id"]
    with TestClient(server.app) as c:
        assert c.get("/reports").status_code == 200
        assert c.get(f"/reports/{rid}").status_code == 200
        assert c.get("/api/reports").json()[0]["report_id"] == rid
        response = c.get(f"/api/reports/{rid}/report.pdf")
        assert response.headers["content-type"] == "application/pdf"
        assert response.content.startswith(b"%PDF")
        assert c.get(f"/api/reports/{rid}/report.json").json()["completed_tests"] == 6
        assert c.get("/reports/not-a-report").status_code == 404
        assert c.post(f"/api/reports/{rid}/pdf").status_code == 403
