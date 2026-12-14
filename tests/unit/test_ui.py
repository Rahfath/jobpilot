"""Tests for the Phase 1 local web UI: pages, CSRF/Origin security, review, history, worker, SSE."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from jobpilot.context import AppContext
from jobpilot.core.config import JobSpySettings, SendingSettings, Settings, SourcesSettings
from jobpilot.core.models import EmailDraft, JobPosting, JobRecord, JobStatus
from jobpilot.delivery.email_applier import SendReport
from jobpilot.pipeline.runner import DraftReport, MatchReport, Pipeline, ScreenReport
from jobpilot.ui.server import create_app, resolve_app_home
from jobpilot.ui.worker import MonitorWorker


def _make_settings(tmp_path: Path, *, dry_run: bool = True) -> Settings:
    (tmp_path / "data" / "logs").mkdir(parents=True, exist_ok=True)
    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{(tmp_path / 'data' / 'jobpilot.db').as_posix()}",
        logs_dir=tmp_path / "data" / "logs",
        profiles_dir=tmp_path / "profiles",
        sources=SourcesSettings(jobspy=JobSpySettings(sites=["indeed"])),
        sending=SendingSettings(dry_run=dry_run, daily_cap=15),
    )


def _seed_drafted_job(app_ctx: AppContext, title: str = "Python Engineer") -> JobRecord:
    posting = JobPosting(
        source="indeed",
        title=title,
        company="Acme Corp",
        description="Send CV to hr@acme.example",
        url="https://example.com/job/1",
        emails=["hr@acme.example"],
    )
    app_ctx.repo.add_if_new(posting)
    job = app_ctx.repo.list_by_status(JobStatus.NEW)[0]
    draft = EmailDraft(
        to="hr@acme.example",
        subject=f"Application: {title}",
        body="Hello, please find my CV attached.",
        attachment=Path("cv_it.pdf"),
    )
    app_ctx.repo.save_draft(job.id, draft, status=JobStatus.DRAFTED)
    return app_ctx.repo.list_by_status(JobStatus.DRAFTED)[0]


def test_resolve_app_home_honors_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    custom = tmp_path / "custom-home"
    monkeypatch.setenv("JOBPILOT_HOME", str(custom))
    assert resolve_app_home() == custom


def test_pages_load_and_static_htmx_served(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_ctx = AppContext(settings)
    _seed_drafted_job(app_ctx)
    app = create_app(settings_loader=lambda: settings)
    client = TestClient(app)

    assert client.get("/").status_code == 200
    assert "Start monitoring" in client.get("/").text
    assert client.get("/static/htmx.min.js").status_code == 200

    for tab in ("waiting", "approved", "sent", "rejected"):
        resp = client.get(f"/jobs?tab={tab}")
        assert resp.status_code == 200

    assert client.get("/history").status_code == 200


def test_security_rejects_missing_token_and_foreign_origin(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(settings_loader=lambda: settings)
    client = TestClient(app)

    # Missing CSRF token
    assert client.post("/worker/start").status_code == 403

    # Wrong CSRF token
    assert client.post("/worker/start", headers={"X-CSRF-Token": "wrong"}).status_code == 403

    # Foreign Origin even with valid CSRF token
    token = app.state.csrf_token
    resp = client.post(
        "/worker/start",
        headers={"X-CSRF-Token": token, "Origin": "https://evil.example"},
    )
    assert resp.status_code == 403

    # Foreign Host even with valid CSRF token
    resp_host = client.post(
        "/worker/start",
        headers={"X-CSRF-Token": token, "Host": "evil.example"},
    )
    assert resp_host.status_code == 403


def test_jobs_approve_edit_skip_and_send(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path, dry_run=True)
    app_ctx = AppContext(settings)
    job = _seed_drafted_job(app_ctx)
    app = create_app(settings_loader=lambda: settings, pipeline_factory=Pipeline)
    client = TestClient(app)
    headers = {"X-CSRF-Token": app.state.csrf_token}

    # Edit draft
    edit_resp = client.post(
        f"/jobs/{job.id}/edit",
        headers=headers,
        data={"subject": "Updated Subject", "body": "Updated body text"},
    )
    assert edit_resp.status_code == 200
    updated = app_ctx.repo.list_by_status(JobStatus.DRAFTED)[0]
    assert updated.draft is not None
    assert updated.draft.subject == "Updated Subject"
    assert updated.draft.body == "Updated body text"

    # Approve draft
    approve_resp = client.post(f"/jobs/{job.id}/approve", headers=headers)
    assert approve_resp.status_code == 200
    assert len(app_ctx.repo.list_by_status(JobStatus.APPROVED)) == 1

    # Send approved in practice mode (dry-run)
    send_resp = client.post("/jobs/send", headers=headers)
    assert send_resp.status_code == 200
    assert "Practice mode" in send_resp.text

    # Seed another job and skip it
    job2 = _seed_drafted_job(app_ctx, title="Backend Dev")
    skip_resp = client.post(f"/jobs/{job2.id}/skip", headers=headers)
    assert skip_resp.status_code == 200
    assert len(app_ctx.repo.list_by_status(JobStatus.SKIPPED)) == 1


def test_history_notes_and_excel_export(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    settings.export.xlsx_path = tmp_path / "data" / "applications.xlsx"
    app_ctx = AppContext(settings)
    job = _seed_drafted_job(app_ctx)
    app_ctx.repo.mark_applied(job.id)

    app = create_app(settings_loader=lambda: settings, pipeline_factory=Pipeline)
    client = TestClient(app)
    headers = {"X-CSRF-Token": app.state.csrf_token}

    notes_resp = client.post(
        f"/history/{job.id}/notes",
        headers=headers,
        data={"my_status": "Interview", "notes": "Call on Tuesday"},
    )
    assert notes_resp.status_code == 200
    applied = app_ctx.repo.list_by_status(JobStatus.APPLIED)[0]
    assert applied.my_status == "Interview"
    assert applied.notes == "Call on Tuesday"

    export_resp = client.get("/history/export")
    assert export_resp.status_code == 200
    assert "spreadsheetml" in export_resp.headers["content-type"]
    assert len(export_resp.content) > 100


def test_worker_start_stop_and_sse_events(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)

    class _FakePipeline:
        def __init__(self, _ctx: AppContext) -> None:
            pass

        def discover(self, _criteria: object, *, respect_intervals: bool = False) -> int:
            return 1

        def screen(self, _criteria: object) -> ScreenReport:
            return ScreenReport(screened=1, filtered_out=0)

        def match(
            self,
            profile_name: str = "default",
            *,
            min_llm_score: int | None = None,
            on_match: Callable[[JobRecord], None] | None = None,
        ) -> MatchReport:
            if on_match is not None:
                now = datetime.now(UTC)
                rec = JobRecord(
                    id=1,
                    dedupe_key="k",
                    posting=JobPosting(
                        source="indeed",
                        title="Cloud Engineer",
                        company="SkyCo",
                        description="Apply",
                        emails=["jobs@sky.example"],
                    ),
                    status=JobStatus.MATCHED,
                    match_score=88,
                    created_at=now,
                    updated_at=now,
                )
                on_match(rec)
            return MatchReport(pre_filtered=0, llm_scored=1, matched=[])

        def draft(
            self,
            profile_name: str = "default",
            *,
            on_draft: Callable[[JobRecord, EmailDraft, bool], None] | None = None,
        ) -> DraftReport:
            return DraftReport(drafted=0, auto_approved=0, failed=0)

        def send(self, *, live: bool, max_count: int | None = None) -> SendReport:
            return SendReport(sent=0, failed=0, previewed=0)

        def export(self) -> None:
            return None

    worker = MonitorWorker(
        settings_loader=lambda: settings,
        pipeline_factory=_FakePipeline,
        lock_path=tmp_path / "data" / "jobpilot.lock",
        interval_seconds=60,
    )
    app = create_app(settings_loader=lambda: settings, worker=worker)
    client = TestClient(app)
    headers = {"X-CSRF-Token": app.state.csrf_token}

    start_resp = client.post("/worker/start", headers=headers)
    assert start_resp.status_code == 200
    assert "Stop monitoring" in start_resp.text

    # Wait briefly for the fake cycle to emit events
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if any(e.kind == "match" for e in worker.recent_events()):
            break
        time.sleep(0.05)

    stop_resp = client.post("/worker/stop", headers=headers)
    assert stop_resp.status_code == 200
    assert "Start monitoring" in stop_resp.text

    # SSE stream returns buffered events cleanly with once=true
    sse_resp = client.get("/events?once=true")
    assert sse_resp.status_code == 200
    assert "Cloud Engineer" in sse_resp.text
