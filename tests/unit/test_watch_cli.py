"""Tests for `jobpilot watch`: cycles, failure recovery, lock handling and the live-send prompt."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from filelock import FileLock
from typer.testing import CliRunner

from jobpilot.cli.app import app
from jobpilot.core.config import JobSpySettings, SendingSettings, Settings, SourcesSettings
from jobpilot.core.models import EmailDraft, JobPosting, JobRecord, JobStatus
from jobpilot.delivery.email_applier import SendReport
from jobpilot.pipeline.runner import DraftReport, MatchReport, ScreenReport

runner = CliRunner()


def _settings(tmp_path: Path, *, sites: list[str], auto: int | None = None) -> Settings:
    return Settings(
        _env_file=None,  # ignore any real .env so the test does not depend on it
        database_url=f"sqlite:///{(tmp_path / 'data' / 'jobpilot.db').as_posix()}",
        sources=SourcesSettings(jobspy=JobSpySettings(sites=sites)),
        sending=SendingSettings(auto_approve_min_score=auto),
    )


def _record() -> JobRecord:
    """A matched job whose title has square brackets, to prove they are printed literally."""
    now = datetime(2026, 12, 14, tzinfo=UTC)
    return JobRecord(
        id=1,
        dedupe_key="k",
        posting=JobPosting(
            source="wordpress:jobseeker",
            title="[Urgent] Software Engineer",
            company="Macktiles",
            description="Send CV to careers@macktiles.com",
            url="https://jobseeker.lk/job-1/",
            emails=["careers@macktiles.com"],
        ),
        status=JobStatus.MATCHED,
        cv_variant="it",
        match_score=82,
        created_at=now,
        updated_at=now,
    )


def _email() -> EmailDraft:
    return EmailDraft(
        to="careers@macktiles.com", subject="Application", body="Hello", attachment=Path("cv.pdf")
    )


def _fake_pipeline(fail_first_discover: bool = False, with_match: bool = False) -> type:
    """A stand-in for Pipeline that does no network or AI work and counts discover calls.

    with_match=True makes it report one matched job and one draft while the stage is running.
    """

    class FakePipeline:
        discover_calls = 0

        def __init__(self, ctx: object) -> None:
            pass

        def discover(self, criteria: object, *, respect_intervals: bool = False) -> int:
            FakePipeline.discover_calls += 1
            if fail_first_discover and FakePipeline.discover_calls == 1:
                raise RuntimeError("site exploded")
            return 2

        def screen(self, criteria: object) -> ScreenReport:
            return ScreenReport(screened=2, filtered_out=0)

        def match(
            self,
            profile_name: str = "default",
            *,
            min_llm_score: int | None = None,
            on_match: Callable[[JobRecord], None] | None = None,
        ) -> MatchReport:
            if on_match is not None and with_match:
                on_match(_record())  # called mid-stage, before the cycle summary line
            return MatchReport(pre_filtered=0, llm_scored=0, matched=[])

        def draft(
            self,
            profile_name: str = "default",
            *,
            on_draft: Callable[[JobRecord, EmailDraft, bool], None] | None = None,
        ) -> DraftReport:
            if on_draft is not None and with_match:
                on_draft(_record(), _email(), False)
            return DraftReport(drafted=0, auto_approved=0, failed=0)

        def send(self, *, live: bool, max_count: int | None = None) -> SendReport:
            return SendReport(sent=0, failed=0, previewed=1)

        def export(self) -> None:
            return None

    return FakePipeline


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, object]:
    """Run watch in a temp folder with no real waiting; returns the recorded sleep calls."""
    monkeypatch.chdir(tmp_path)
    sleeps: list[float] = []
    monkeypatch.setattr("jobpilot.cli.app._sleep", sleeps.append)
    return {"sleeps": sleeps, "tmp": tmp_path, "monkeypatch": monkeypatch}


def _use(harness: dict[str, object], settings: Settings, pipeline: type) -> None:
    monkeypatch = harness["monkeypatch"]
    assert isinstance(monkeypatch, pytest.MonkeyPatch)
    monkeypatch.setattr("jobpilot.cli.app.load_settings", lambda *a, **k: settings)
    monkeypatch.setattr("jobpilot.cli.app.Pipeline", pipeline)


def test_watch_runs_the_requested_cycles_and_waits_between_them(harness: dict[str, object]) -> None:
    _use(harness, _settings(harness["tmp"], sites=["linkedin"]), _fake_pipeline())  # type: ignore[arg-type]

    result = runner.invoke(app, ["watch", "--cycles", "2", "--interval", "5"])

    assert result.exit_code == 0, result.output
    assert "Cycle 1" in result.output and "Cycle 2" in result.output
    sleeps = harness["sleeps"]
    assert isinstance(sleeps, list)
    assert len(sleeps) == 1  # no wait after the last cycle
    assert 300 <= sleeps[0] <= 330  # 5 minutes plus at most 10% jitter


def test_a_failing_cycle_is_logged_and_the_loop_continues(harness: dict[str, object]) -> None:
    _use(
        harness,
        _settings(harness["tmp"], sites=["linkedin"]),  # type: ignore[arg-type]
        _fake_pipeline(fail_first_discover=True),
    )

    result = runner.invoke(app, ["watch", "--cycles", "2"])

    assert result.exit_code == 0, result.output
    assert "Cycle 1 failed" in result.output
    assert "Cycle 2" in result.output
    sleeps = harness["sleeps"]
    assert isinstance(sleeps, list)
    assert len(sleeps) == 1
    assert sleeps[0] >= 30 * 60 * 2 * 0.99  # backed off to 2x after one failure


def test_cycle_is_skipped_when_another_run_holds_the_lock(harness: dict[str, object]) -> None:
    tmp = harness["tmp"]
    assert isinstance(tmp, Path)
    _use(harness, _settings(tmp, sites=["linkedin"]), _fake_pipeline())  # type: ignore[arg-type]
    (tmp / "data").mkdir(parents=True, exist_ok=True)

    with FileLock(str(tmp / "data" / "jobpilot.lock"), timeout=0):
        result = runner.invoke(app, ["watch", "--cycles", "1"])

    assert result.exit_code == 0, result.output
    assert "skipped" in result.output


def test_no_sources_configured_exits_with_an_error(harness: dict[str, object]) -> None:
    _use(harness, _settings(harness["tmp"], sites=[]), _fake_pipeline())  # type: ignore[arg-type]

    result = runner.invoke(app, ["watch", "--cycles", "1"])

    assert result.exit_code == 1
    assert "No job sources" in result.output


def test_live_auto_approve_needs_typed_yes(harness: dict[str, object]) -> None:
    _use(
        harness,
        _settings(harness["tmp"], sites=["linkedin"], auto=85),  # type: ignore[arg-type]
        _fake_pipeline(),
    )

    refused = runner.invoke(app, ["watch", "--live", "--cycles", "1"], input="no\n")
    assert refused.exit_code == 1
    assert "Not started" in refused.output

    accepted = runner.invoke(app, ["watch", "--live", "--cycles", "1"], input="yes\n")
    assert accepted.exit_code == 0, accepted.output
    assert "Cycle 1" in accepted.output


def test_interval_below_minimum_is_rejected(harness: dict[str, object]) -> None:
    _use(harness, _settings(harness["tmp"], sites=["linkedin"]), _fake_pipeline())  # type: ignore[arg-type]

    result = runner.invoke(app, ["watch", "--interval", "1", "--cycles", "1"])

    assert result.exit_code != 0


def test_matches_and_drafts_are_listed_live_before_the_cycle_summary(
    harness: dict[str, object],
) -> None:
    _use(
        harness,
        _settings(harness["tmp"], sites=["linkedin"]),  # type: ignore[arg-type]
        _fake_pipeline(with_match=True),
    )

    result = runner.invoke(app, ["watch", "--cycles", "1"])

    assert result.exit_code == 0, result.output
    out = result.output
    assert "MATCH" in out
    assert "[Urgent] Software Engineer" in out  # brackets are shown, not treated as markup
    assert "Macktiles" in out and "careers@macktiles.com" in out
    assert "https://jobseeker.lk/job-1/" in out
    assert "draft waiting for your review" in out
    # The job is announced while the cycle runs, not in the summary printed after it.
    assert out.index("MATCH") < out.index("Cycle 1:")
