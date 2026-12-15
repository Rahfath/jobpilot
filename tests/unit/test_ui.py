"""Tests for the Phase 1 local web UI: pages, CSRF/Origin security, review, history, worker, SSE."""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from jobpilot.context import AppContext
from jobpilot.core.config import (
    JobSpySettings,
    SendingSettings,
    Settings,
    SourcesSettings,
    load_settings,
)
from jobpilot.core.diagnostics import DiagnosticCheck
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

        def discover(self, _criteria: object, **_kw: object) -> int:
            return 1

        def screen(self, _criteria: object, **_kw: object) -> ScreenReport:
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


def test_check_now_skips_the_wait_and_ignores_site_intervals(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    calls: list[bool] = []

    class _FakePipeline:
        def __init__(self, _ctx: AppContext) -> None:
            pass

        def discover(
            self, _criteria: object, *, respect_intervals: bool = False, **_kw: object
        ) -> int:
            calls.append(respect_intervals)
            return 0

        def screen(self, _criteria: object, **_kw: object) -> ScreenReport:
            return ScreenReport(screened=0, filtered_out=0)

        def match(self, profile_name: str = "default", **_kw: object) -> MatchReport:
            return MatchReport(pre_filtered=0, llm_scored=0, matched=[])

        def draft(self, profile_name: str = "default", **_kw: object) -> DraftReport:
            return DraftReport(drafted=0, auto_approved=0, failed=0)

        def send(self, *, live: bool, max_count: int | None = None) -> SendReport:
            return SendReport(sent=0, failed=0, previewed=0)

        def export(self) -> None:
            return None

    worker = MonitorWorker(
        settings_loader=lambda: settings,
        pipeline_factory=_FakePipeline,
        lock_path=tmp_path / "data" / "jobpilot.lock",
        interval_seconds=3600,  # would wait an hour without "Check now"
    )
    app = create_app(settings_loader=lambda: settings, worker=worker)
    client = TestClient(app)
    headers = {"X-CSRF-Token": app.state.csrf_token}

    assert worker.check_now() is False  # not running yet
    assert client.post("/worker/check-now").status_code == 403  # token required

    client.post("/worker/start", headers=headers)
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and not worker.status_snapshot()["stage"].startswith(
        "Waiting"
    ):
        time.sleep(0.05)
    assert "Check now" in client.get("/worker/status").text

    resp = client.post("/worker/check-now", headers=headers)
    assert resp.status_code == 200
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline and len(calls) < 2:
        time.sleep(0.05)
    assert calls[0] is True  # normal cycle respects each site's own wait
    assert calls[1] is False  # forced cycle skips it

    worker.stop()
    assert worker.check_now() is False  # stopped again


def test_jobs_can_be_sorted_newest_or_oldest_first_and_show_dates(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app_ctx = AppContext(settings)
    _seed_drafted_job(app_ctx, title="Older Role")
    _seed_drafted_job(app_ctx, title="Newer Role")
    app = create_app(settings_loader=lambda: settings)
    client = TestClient(app)

    # Make "Older Role" clearly older than "Newer Role".
    from sqlalchemy import update

    from jobpilot.infra.tables import JobRow

    with app_ctx.repo._session_factory() as session:  # noqa: SLF001
        session.execute(
            update(JobRow).where(JobRow.id == 1).values(created_at=datetime(2026, 1, 1, tzinfo=UTC))
        )
        session.commit()

    newest = client.get("/jobs?tab=waiting&sort=new").text
    oldest = client.get("/jobs?tab=waiting&sort=old").text
    assert newest.index("Newer Role") < newest.index("Older Role")
    assert oldest.index("Older Role") < oldest.index("Newer Role")
    assert "Found: 01 Jan 2026" in newest
    # The sort button lives in the tab row and flips the order, keeping the current tab.
    assert "Newest first" in newest and "/jobs?tab=waiting&sort=old" in newest
    assert "Oldest first" in oldest and "/jobs?tab=waiting&sort=new" in oldest
    # Tab links keep the chosen order.
    assert "/jobs?tab=approved&sort=old" in oldest
    # Posted/Found dates are on their own line, not in the company/source line.
    assert 'class="muted job-dates"' in newest

    # An unknown sort value falls back to newest first and the page still loads.
    fallback = client.get("/jobs?tab=waiting&sort=nonsense")
    assert fallback.status_code == 200
    assert fallback.text.index("Newer Role") < fallback.text.index("Older Role")


def test_first_run_redirects_to_setup_and_wizard_saves(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    (tmp_path / "data" / "logs").mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{(tmp_path / 'data' / 'jobpilot.db').as_posix()}"

    def _loader() -> Settings:
        s = load_settings(config_path=cfg_path, env_file=env_path)
        s.database_url = db_url
        s.logs_dir = tmp_path / "data" / "logs"
        s.profiles_dir = tmp_path / "profiles"
        return s

    app = create_app(
        settings_loader=_loader,
        config_path=cfg_path,
        env_path=env_path,
        redirect_first_run=True,
    )
    client = TestClient(app)

    # First run redirects / -> /setup
    root_resp = client.get("/", follow_redirects=False)
    assert root_resp.status_code == 302
    assert root_resp.headers["location"] == "/setup"

    setup_get = client.get("/setup")
    assert setup_get.status_code == 200
    assert "Welcome to jobpilot" in setup_get.text

    headers = {"X-CSRF-Token": app.state.csrf_token}
    setup_post = client.post(
        "/setup",
        headers=headers,
        data={
            "name": "Jane Doe",
            "signature": "Best,\nJane",
            "smtp_user": "jane@gmail.com",
            "smtp_app_password": "secret-app-password",
            "llm_api_key": "secret-llm-key",
            "country": "qatar",
            "keywords": "python, backend",
            "work_type": "remote",
            "posted_within_days": "7",
            "min_llm_score": "75",
            "sites": ["indeed", "google"],
        },
        follow_redirects=False,
    )
    assert setup_post.status_code == 303
    assert cfg_path.is_file()
    assert env_path.is_file()
    assert (tmp_path / "profiles" / "default" / "profile.yaml").is_file()

    # Now / loads dashboard directly
    assert client.get("/", follow_redirects=False).status_code == 200


def test_settings_save_masks_secrets_and_cv_upload_validates_pdf(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    (tmp_path / "data" / "logs").mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{(tmp_path / 'data' / 'jobpilot.db').as_posix()}"

    def _loader() -> Settings:
        s = load_settings(config_path=cfg_path, env_file=env_path)
        s.database_url = db_url
        s.logs_dir = tmp_path / "data" / "logs"
        s.profiles_dir = tmp_path / "profiles"
        return s

    app = create_app(
        settings_loader=_loader,
        config_path=cfg_path,
        env_path=env_path,
    )
    client = TestClient(app)
    headers = {"X-CSRF-Token": app.state.csrf_token}

    save_resp = client.post(
        "/settings",
        headers=headers,
        data={
            "name": "Jane Doe",
            "email": "jane@gmail.com",
            "smtp_user": "jane@gmail.com",
            "smtp_app_password": "my-secret-smtp-pass",
            "llm_api_key": "my-secret-llm-key",
            "country": "worldwide",
            "keywords": "python",
            "work_type": "any",
            "posted_within_days": "14",
            "min_llm_score": "80",
            "sites": ["indeed"],
            "practice_mode": "on",
            "daily_cap": "12",
            "require_review": "on",
        },
    )
    assert save_resp.status_code == 200
    assert "Settings saved" in save_resp.text
    # Secrets must never be echoed back to the page
    assert "my-secret-smtp-pass" not in save_resp.text
    assert "my-secret-llm-key" not in save_resp.text
    assert "my-secret-smtp-pass" not in cfg_path.read_text(encoding="utf-8")
    assert "my-secret-llm-key" in env_path.read_text(encoding="utf-8")

    # Non-PDF upload is rejected
    bad_cv = client.post(
        "/settings/cv",
        headers=headers,
        data={"variant": "it"},
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert bad_cv.status_code == 400
    assert "Only PDF files" in bad_cv.text

    # Valid PDF upload succeeds
    good_cv = client.post(
        "/settings/cv",
        headers=headers,
        data={"variant": "it"},
        files={"file": ("cv.pdf", b"%PDF-1.4\n...", "application/pdf")},
    )
    assert good_cv.status_code == 200
    assert "cv.pdf" in good_cv.text  # the uploaded name is kept, not renamed

    # Delete CV removes it
    del_cv = client.post("/settings/cv/it/delete", headers=headers)
    assert del_cv.status_code == 200
    assert "Removed CV" in del_cv.text

    # WordPress job site add / display / delete
    bad_wp = client.post(
        "/settings/sources/wordpress",
        headers=headers,
        data={"wp_name": "jobseeker", "wp_url": "not-a-url"},
    )
    assert bad_wp.status_code == 400

    add_wp = client.post(
        "/settings/sources/wordpress",
        headers=headers,
        data={"wp_name": "jobseeker", "wp_url": "https://jobseeker.lk"},
    )
    assert add_wp.status_code == 200
    assert "jobseeker" in add_wp.text
    assert "https://jobseeker.lk" in client.get("/settings").text

    del_wp = client.post("/settings/sources/wordpress/jobseeker/delete", headers=headers)
    assert del_wp.status_code == 200
    assert "Removed" in del_wp.text


def test_settings_test_buttons_and_health_page(tmp_path: Path) -> None:
    settings = _make_settings(tmp_path)
    app = create_app(
        settings_loader=lambda: settings,
        llm_checker=lambda _s: DiagnosticCheck(name="LLM API", status="PASS", detail="Key works"),
        smtp_checker=lambda _s: DiagnosticCheck(
            name="SMTP login", status="FAIL", detail="Bad password"
        ),
        diagnostics_runner=lambda **_kw: [
            DiagnosticCheck(name="Config (config.yaml)", status="PASS", detail="Loaded"),
            DiagnosticCheck(
                name="SMTP login",
                status="FAIL",
                detail="Bad password",
                fix="Check your App Password.",
            ),
        ],
    )
    client = TestClient(app)
    headers = {"X-CSRF-Token": app.state.csrf_token}

    llm_resp = client.post("/settings/test-llm", headers=headers, data={"llm_api_key": "abc"})
    assert llm_resp.status_code == 200
    assert "PASS: Key works" in llm_resp.text

    smtp_resp = client.post("/settings/test-smtp", headers=headers, data={"smtp_user": "a@b.c"})
    assert smtp_resp.status_code == 200
    assert "FAIL: Bad password" in smtp_resp.text

    health_resp = client.get("/health")
    assert health_resp.status_code == 200
    assert "Check your App Password." in health_resp.text

    health_rerun = client.post("/health/run", headers=headers)
    assert health_rerun.status_code == 200
    assert "Needs attention" in health_rerun.text


def test_new_search_fields_save_and_suggestions_come_from_the_cv(tmp_path: Path) -> None:
    from jobpilot.matching.suggest import CvSuggestions

    cfg_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    db_url = f"sqlite:///{(tmp_path / 'data' / 'jobpilot.db').as_posix()}"
    (tmp_path / "data" / "logs").mkdir(parents=True, exist_ok=True)

    def _loader() -> Settings:
        s = load_settings(config_path=cfg_path, env_file=env_path)
        s.database_url = db_url
        s.logs_dir = tmp_path / "data" / "logs"
        s.profiles_dir = tmp_path / "profiles"
        return s

    def fake_suggester(_s: Settings, _profile: str) -> CvSuggestions:
        return CvSuggestions(keywords=["QA engineer", "<b>tester</b>"], years_experience=3)

    app = create_app(
        settings_loader=_loader,
        config_path=cfg_path,
        env_path=env_path,
        cv_suggester=fake_suggester,
    )
    client = TestClient(app)
    headers = {"X-CSRF-Token": app.state.csrf_token}

    # The default country is worldwide, not a specific country.
    assert _loader().search.country is None

    form = {
        "name": "Jane Doe",
        "country": "worldwide",
        "keywords": "python",
        "work_type": "any",
        "posted_within_days": "7",
        "min_llm_score": "70",
        "sites": ["linkedin"],
        "practice_mode": "on",
        "daily_cap": "15",
        "require_review": "on",
        "city": "Colombo",
        "my_experience_years": "2",
        "min_salary_monthly": "100,000",
        "salary_currency": "lkr",
    }
    saved = client.post("/settings", headers=headers, data=form)
    assert saved.status_code == 200
    assert "Settings saved" in saved.text
    search = _loader().search
    assert (search.country, search.city) == (None, "Colombo")
    assert (search.my_experience_years, search.min_salary_monthly) == (2, 100000)
    assert search.salary_currency == "LKR"

    # A bad number is reported instead of crashing, and nothing is half-saved.
    bad = client.post("/settings", headers=headers, data={**form, "my_experience_years": "two"})
    assert "Years of experience must be a whole number." in bad.text
    assert _loader().search.my_experience_years == 2

    # Suggestions are shown as clickable choices, and the AI's text is escaped.
    suggest = client.post("/settings/suggest-keywords", headers=headers)
    assert suggest.status_code == 200
    assert "QA engineer" in suggest.text and "Use 3 years of experience" in suggest.text
    assert "<b>tester</b>" not in suggest.text

    # Without a CV the default suggester explains what to do first.
    plain_app = create_app(settings_loader=_loader, config_path=cfg_path, env_path=env_path)
    plain = TestClient(plain_app)
    resp = plain.post(
        "/settings/suggest-keywords", headers={"X-CSRF-Token": plain_app.state.csrf_token}
    )
    assert "Upload a CV first" in resp.text


def test_level_type_and_word_lists_save_from_settings(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    db_url = f"sqlite:///{(tmp_path / 'data' / 'jobpilot.db').as_posix()}"
    (tmp_path / "data" / "logs").mkdir(parents=True, exist_ok=True)

    def _loader() -> Settings:
        s = load_settings(config_path=cfg_path, env_file=env_path)
        s.database_url = db_url
        s.logs_dir = tmp_path / "data" / "logs"
        s.profiles_dir = tmp_path / "profiles"
        return s

    app = create_app(settings_loader=_loader, config_path=cfg_path, env_path=env_path)
    client = TestClient(app)
    headers = {"X-CSRF-Token": app.state.csrf_token}
    form = {
        "name": "Jane Doe",
        "country": "worldwide",
        "keywords": "python",
        "work_type": "any",
        "posted_within_days": "7",
        "min_llm_score": "70",
        "sites": ["linkedin"],
        "practice_mode": "on",
        "daily_cap": "15",
        "require_review": "on",
        "job_levels": ["senior", "junior"],
        "job_types": ["contract", "full_time"],
        "exclude_words": "driver, Nurse, driver",
        "must_mention": "python, react",
    }
    assert client.post("/settings", headers=headers, data=form).status_code == 200
    saved = _loader()
    assert saved.search.job_levels == ["junior", "senior"]  # stored in a fixed order
    assert saved.search.job_types == ["full_time", "contract"]
    assert saved.filters.exclude_title_words == ["driver", "Nurse"]  # repeats dropped
    assert saved.filters.must_mention_words == ["python", "react"]

    page = client.get("/settings").text
    assert 'name="job_levels" value="junior" checked' in page
    assert 'value="driver, Nurse"' in page

    # Unticking everything means "any".
    cleared = {k: v for k, v in form.items() if k not in {"job_levels", "job_types"}}
    client.post("/settings", headers=headers, data={**cleared, "must_mention": ""})
    again = _loader()
    assert again.search.job_levels == [] and again.search.job_types == []
    assert again.filters.must_mention_words == []


def _ui_app(tmp_path: Path, *, with_key: bool, suggester: Any = None) -> Any:
    cfg_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"
    if with_key:
        env_path.write_text("JOBPILOT_LLM__API_KEY=test-key\n", encoding="utf-8")
    db_url = f"sqlite:///{(tmp_path / 'data' / 'jobpilot.db').as_posix()}"
    (tmp_path / "data" / "logs").mkdir(parents=True, exist_ok=True)

    def _loader() -> Settings:
        s = load_settings(config_path=cfg_path, env_file=env_path)
        s.database_url = db_url
        s.logs_dir = tmp_path / "data" / "logs"
        s.profiles_dir = tmp_path / "profiles"
        return s

    kwargs: dict[str, Any] = {"cv_suggester": suggester} if suggester else {}
    app = create_app(settings_loader=_loader, config_path=cfg_path, env_path=env_path, **kwargs)
    return app, _loader


def test_uploading_a_cv_reads_it_and_the_wizard_offers_suggestions(tmp_path: Path) -> None:
    from jobpilot.matching.suggest import CvSuggestions

    seen: list[str] = []

    def suggester(s: Settings, _profile: str) -> CvSuggestions:
        seen.append(s.llm.api_key.get_secret_value() if s.llm.api_key else "")
        return CvSuggestions(keywords=["QA engineer", "tester"], years_experience=2)

    app, _ = _ui_app(tmp_path, with_key=True, suggester=suggester)
    client = TestClient(app)
    headers = {"X-CSRF-Token": app.state.csrf_token}

    # The wizard has the button, like the Settings page.
    wizard = client.get("/setup")
    assert "Suggest from my CV" in wizard.text and "addKeyword" in wizard.text

    pdf = {"file": ("My CV.pdf", b"%PDF-1.4 body", "application/pdf")}
    up = client.post("/settings/cv", headers=headers, data={"variant": "it"}, files=pdf)
    assert up.status_code == 200
    assert "My CV.pdf" in up.text  # the uploaded name is kept
    assert "Read your CV. Searches will include: QA engineer, tester." in up.text

    # An AI key typed on the page (not saved yet) is used for the suggestion only.
    typed = client.post(
        "/settings/suggest-keywords", headers=headers, data={"llm_api_key": "typed-key"}
    )
    assert "QA engineer" in typed.text
    assert seen[-1] == "typed-key"


def test_upload_without_an_ai_key_explains_instead_of_failing(tmp_path: Path) -> None:
    app, _ = _ui_app(tmp_path, with_key=False)
    client = TestClient(app)
    pdf = {"file": ("cv.pdf", b"%PDF-1.4 body", "application/pdf")}
    up = client.post(
        "/settings/cv",
        headers={"X-CSRF-Token": app.state.csrf_token},
        data={"variant": "it"},
        files=pdf,
    )
    assert up.status_code == 200
    assert "Add your AI key in Settings" in up.text


def test_cv_search_switches_save_and_dashboard_shows_the_funnel(tmp_path: Path) -> None:
    app, loader = _ui_app(tmp_path, with_key=False)
    client = TestClient(app)
    headers = {"X-CSRF-Token": app.state.csrf_token}
    form = {
        "name": "Jane Doe",
        "country": "worldwide",
        "keywords": "python",
        "work_type": "any",
        "posted_within_days": "7",
        "min_llm_score": "70",
        "sites": ["linkedin"],
        "practice_mode": "on",
        "daily_cap": "15",
        "require_review": "on",
    }
    # Both boxes ticked.
    client.post(
        "/settings",
        headers=headers,
        data={**form, "use_cv_keywords": "on", "require_relevance": "on"},
    )
    saved = loader()
    assert saved.search.use_cv_keywords is True and saved.filters.require_relevance is True
    # Both unticked.
    client.post("/settings", headers=headers, data=form)
    saved = loader()
    assert saved.search.use_cv_keywords is False and saved.filters.require_relevance is False

    # The dashboard explains where jobs went once there are some.
    app_ctx = AppContext(loader())
    _seed_drafted_job(app_ctx)
    page = client.get("/").text
    assert "Where your jobs went" in page and "scored by AI" in page


def test_ui_start_writes_a_log_file_in_the_app_home(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import logging

    from jobpilot.ui.server import run_ui_server

    home = tmp_path / "home"
    monkeypatch.setenv("JOBPILOT_HOME", str(home))
    monkeypatch.chdir(tmp_path)  # restored after the test; run_ui_server changes folder
    started: list[tuple[str, int]] = []

    class _FakeServer:
        def __init__(self, config: Any) -> None:
            self.config = config
            self.should_exit = False

        def run(self) -> None:
            started.append((self.config.host, self.config.port))

    monkeypatch.setattr("uvicorn.Server", _FakeServer)

    try:
        run_ui_server(port=8765, open_browser=False)
        logging.getLogger("jobpilot.test").warning("something to remember")
        for handler in logging.getLogger("jobpilot").handlers:
            handler.flush()
        log_text = (home / "data" / "logs" / "jobpilot.log").read_text(encoding="utf-8")
    finally:
        logger = logging.getLogger("jobpilot")
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)

    assert started == [("127.0.0.1", 8765)]  # still local only
    assert "jobpilot UI started at http://127.0.0.1:8765" in log_text
    assert "something to remember" in log_text


def test_ctrl_c_stops_the_server_quietly() -> None:
    import threading

    from jobpilot.ui.server import serve_until_interrupted

    class _Server:
        should_exit = False

        def run(self) -> None:
            while not self.should_exit:
                time.sleep(0.01)

    server = _Server()
    calls: list[int] = []

    def ctrl_c(_thread: threading.Thread) -> None:
        calls.append(1)
        raise KeyboardInterrupt  # what pressing Ctrl+C does while the main thread waits

    serve_until_interrupted(server, poll=ctrl_c)  # returns normally: no traceback

    assert calls == [1]
    assert server.should_exit is True


def test_live_feed_ends_when_the_server_is_shutting_down(tmp_path: Path) -> None:
    import threading

    from jobpilot.ui.server import begin_shutdown

    settings = _make_settings(tmp_path)
    worker = MonitorWorker(settings_loader=lambda: settings)
    worker.emit("info", "Something happened.")
    app = create_app(settings_loader=lambda: settings, worker=worker)
    client = TestClient(app)

    begin_shutdown(app)  # what Ctrl+C triggers before the server stops

    result: list[str] = []
    thread = threading.Thread(target=lambda: result.append(client.get("/events").text), daemon=True)
    thread.start()
    thread.join(timeout=10)

    assert not thread.is_alive(), "the live feed kept the connection open during shutdown"
    assert "Something happened." in result[0]  # buffered events are still delivered
