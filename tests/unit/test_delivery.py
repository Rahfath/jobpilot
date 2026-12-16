"""Unit tests for safe email sending (dry-run, daily cap, crash safety, CLI)."""

from __future__ import annotations

import threading
from contextlib import contextmanager
from pathlib import Path

import pytest
from typer.testing import CliRunner

from jobpilot.cli.app import app
from jobpilot.core.config import SendingSettings, load_settings
from jobpilot.core.models import EmailDraft, JobPosting, JobStatus
from jobpilot.delivery.email_applier import EmailApplier
from jobpilot.infra.db import create_session_factory
from jobpilot.infra.mailer import MailError
from jobpilot.infra.repository import JobRepository

runner = CliRunner()


def _seed_approved(repo: JobRepository, count: int, attachment: Path) -> list[int]:
    postings = [
        JobPosting(
            source="jobspy:indeed",
            title=f"Role {i}",
            company=f"Company {i}",
            description="desc",
            emails=[f"hr{i}@example.com"],
        )
        for i in range(count)
    ]
    repo.add_new(postings)
    ids: list[int] = []
    for job in repo.list_by_status(JobStatus.NEW):
        draft = EmailDraft(
            to=job.posting.emails[0],
            subject=f"Application for {job.posting.title}",
            body="Hello",
            attachment=attachment,
        )
        repo.save_draft(job.id, draft, status=JobStatus.APPROVED)
        ids.append(job.id)
    return ids


def test_email_applier_dry_run_cap_and_error_isolation(tmp_path: Path) -> None:
    db_path = tmp_path / "jobpilot.db"
    repo = JobRepository(create_session_factory(f"sqlite:///{db_path}"))
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    _seed_approved(repo, 4, pdf)

    sent_to: list[str] = []

    class _FakeSmtp:
        def send(self, draft: EmailDraft) -> None:
            if draft.to == "hr1@example.com":
                raise MailError("550 mailbox unavailable")
            sent_to.append(draft.to)

    class _FakeMailer:
        @contextmanager
        def session(self):  # type: ignore[no-untyped-def]
            yield _FakeSmtp()

    cfg = SendingSettings(daily_cap=3, delay_seconds=(0, 0))
    applier = EmailApplier(_FakeMailer(), repo, cfg)  # type: ignore[arg-type]

    # Dry-run previews up to budget (3) without calling SMTP
    dry = applier.send_approved(live=False)
    assert dry.previewed == 3
    assert dry.sent == 0
    assert sent_to == []
    assert repo.count_by_status() == {JobStatus.APPROVED: 4}

    # Live send with daily_cap=3: hr0 -> applied, hr1 -> failed, hr2 -> applied
    live = applier.send_approved(live=True)
    assert live.sent == 2
    assert live.failed == 1
    assert sent_to == ["hr0@example.com", "hr2@example.com"]
    assert repo.count_by_status() == {
        JobStatus.APPLIED: 2,
        JobStatus.FAILED: 1,
        JobStatus.APPROVED: 1,
    }

    # Cap remaining: 3 - 2 = 1 -> sends hr3
    second = applier.send_approved(live=True)
    assert second.sent == 1
    assert sent_to == ["hr0@example.com", "hr2@example.com", "hr3@example.com"]


def test_each_email_gets_its_own_session_and_stop_interrupts_wait(tmp_path: Path) -> None:
    repo = JobRepository(create_session_factory(f"sqlite:///{tmp_path / 'jobpilot.db'}"))
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    _seed_approved(repo, 4, pdf)

    sessions = 0
    sent_to: list[str] = []

    class _FakeSmtp:
        def send(self, draft: EmailDraft) -> None:
            sent_to.append(draft.to)

    class _FakeMailer:
        @contextmanager
        def session(self):  # type: ignore[no-untyped-def]
            nonlocal sessions
            sessions += 1
            yield _FakeSmtp()

    cfg = SendingSettings(daily_cap=5, delay_seconds=(0, 0))
    applier = EmailApplier(_FakeMailer(), repo, cfg)  # type: ignore[arg-type]
    report = applier.send_approved(live=True, max_count=2, stop_event=threading.Event())
    assert report.sent == 2
    assert sessions == 2  # a new login per email, never one left idle through the wait

    # A stop request during the wait leaves the remaining job approved.
    stop = threading.Event()
    stop.set()
    long_wait = SendingSettings(daily_cap=5, delay_seconds=(300, 300))
    stopped = EmailApplier(_FakeMailer(), repo, long_wait)  # type: ignore[arg-type]
    result = stopped.send_approved(live=True, stop_event=stop)
    assert result.sent == 1
    assert repo.count_by_status()[JobStatus.APPROVED] == 1


def test_crash_after_sending_never_resends(tmp_path: Path) -> None:
    db_path = tmp_path / "jobpilot.db"
    repo = JobRepository(create_session_factory(f"sqlite:///{db_path}"))
    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    _seed_approved(repo, 1, pdf)

    class _CrashSmtp:
        def send(self, _draft: EmailDraft) -> None:
            raise RuntimeError("simulated power loss")

    class _CrashMailer:
        @contextmanager
        def session(self):  # type: ignore[no-untyped-def]
            yield _CrashSmtp()

    applier = EmailApplier(
        _CrashMailer(),  # type: ignore[arg-type]
        repo,
        SendingSettings(daily_cap=5, delay_seconds=(0, 0)),
    )
    with pytest.raises(RuntimeError, match="simulated power loss"):
        applier.send_approved(live=True)

    # Job is stuck in SENDING, so a subsequent run will never pick it up again
    assert repo.count_by_status() == {JobStatus.SENDING: 1}
    follow_up = applier.send_approved(live=True)
    assert follow_up.sent == 0


def test_send_cli_dry_run_and_live_max(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(app, ["init"]).exit_code == 0

    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.4")
    settings = load_settings()
    repo = JobRepository(create_session_factory(settings.database_url))
    _seed_approved(repo, 2, pdf)

    sent_to: list[str] = []

    class _FakeSmtp:
        def send(self, draft: EmailDraft) -> None:
            sent_to.append(draft.to)

    class _FakeMailer:
        @contextmanager
        def session(self):  # type: ignore[no-untyped-def]
            yield _FakeSmtp()

    monkeypatch.setattr(
        "jobpilot.context.AppContext.applier",
        property(
            lambda self: EmailApplier(
                _FakeMailer(),  # type: ignore[arg-type]
                self.repo,
                SendingSettings(daily_cap=10, delay_seconds=(0, 0)),
            )
        ),
    )

    dry_res = runner.invoke(app, ["send"])
    assert dry_res.exit_code == 0, dry_res.output
    assert "DRY-RUN" in dry_res.output
    assert sent_to == []

    live_res = runner.invoke(app, ["send", "--live", "--max", "1"])
    assert live_res.exit_code == 0, live_res.output
    assert "LIVE" in live_res.output
    assert len(sent_to) == 1
