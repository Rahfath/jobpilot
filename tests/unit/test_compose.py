"""Unit tests for email drafting, salary-figure guard, auto-approve, and review CLI."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner

from jobpilot.cli.app import app
from jobpilot.compose.writer import DraftWriter, contains_salary_figure
from jobpilot.core.config import load_settings
from jobpilot.core.models import CandidateProfile, JobPosting, JobRecord, JobStatus, MatchResult
from jobpilot.infra.db import create_session_factory
from jobpilot.infra.repository import JobRepository

runner = CliRunner()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("I expect $80,000 per year.", True),
        ("Expected salary: QAR 12,000", True),
        ("Looking for 90k base.", True),
        ("Compensation is open to discussion.", False),
        ("I have 5 years of Python experience.", False),
    ],
)
def test_contains_salary_figure(text: str, expected: bool) -> None:
    assert contains_salary_figure(text) is expected


def test_draft_writer_renders_template_and_retries_salary_leak(tmp_path: Path) -> None:
    responses = iter(
        [
            "I am excited to apply for Backend Dev at Acme. Expected salary is $95,000.",
            "I am excited to apply for Backend Dev at Acme. My compensation is open to discussion.",
        ]
    )

    class _FakeLLM:
        def text(self, *, system: str, user: str) -> str:
            _ = system, user
            return next(responses)

    writer = DraftWriter(_FakeLLM())  # type: ignore[arg-type]
    cv_path = tmp_path / "cv_it.pdf"
    cv_path.write_bytes(b"%PDF-1.4")
    now = datetime.now(UTC)
    record = JobRecord(
        id=1,
        dedupe_key="k1",
        posting=JobPosting(
            source="jobspy:indeed",
            title="Backend Dev",
            company="Acme",
            description="Python role",
            emails=["hr@acme.example"],
        ),
        status=JobStatus.MATCHED,
        created_at=now,
        updated_at=now,
    )
    profile = CandidateProfile(name="Jane Doe", signature="Regards,\nJane Doe")

    draft = writer.draft(record, profile, "Python developer", cv_path)
    assert draft.to == "hr@acme.example"
    assert draft.subject == "Application for Backend Dev - Jane Doe"
    assert draft.attachment == cv_path
    assert draft.body.startswith("Dear Hiring Team,")
    assert "open to discussion" in draft.body
    assert "Regards,\nJane Doe" in draft.body
    assert not contains_salary_figure(draft.body)


def test_review_cli_drafts_auto_approves_and_prompts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(app, ["init"]).exit_code == 0

    profile_dir = tmp_path / "profiles" / "default"
    (profile_dir / "profile.yaml").write_text(
        "name: Jane Doe\nresumes:\n  it: cv_it.pdf\n",
        encoding="utf-8",
    )
    (profile_dir / "cv_it.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "config.yaml").write_text(
        "sending:\n  auto_approve_min_score: 90\n",
        encoding="utf-8",
    )

    settings = load_settings()
    repo = JobRepository(create_session_factory(settings.database_url))
    repo.add_new(
        [
            JobPosting(
                source="jobspy:indeed",
                title="Role A",
                company="Comp A",
                description="desc",
                emails=["a@example.com"],
            ),
            JobPosting(
                source="jobspy:indeed",
                title="Role B",
                company="Comp B",
                description="desc",
                emails=["b@example.com"],
            ),
            JobPosting(
                source="jobspy:indeed",
                title="Role C",
                company="Comp C",
                description="desc",
                emails=["c@example.com"],
            ),
        ]
    )
    for job, score in zip(repo.list_by_status(JobStatus.NEW), [95, 80, 75], strict=True):
        repo.save_match_result(
            job.id,
            status=JobStatus.MATCHED,
            cv_variant="it",
            embed_score=0.8,
            match_result=MatchResult(score=score, decision="apply", reason="Good fit"),
        )

    monkeypatch.setattr("jobpilot.matching.resumes.extract_pdf_text", lambda _p: "Python CV")

    class _FakeEmbedder:
        model_name = "fake"

        def embed(self, texts: list[str]) -> object:
            import numpy as np

            return np.ones((len(texts), 2), dtype=np.float32)

    class _FakeLLM:
        def text(self, *, system: str, user: str) -> str:
            _ = system, user
            return "I am excited to apply for this role."

    monkeypatch.setattr(
        "jobpilot.context.AppContext.embedder", property(lambda _s: _FakeEmbedder())
    )
    monkeypatch.setattr("jobpilot.context.AppContext.llm", property(lambda _s: _FakeLLM()))

    # Role A (95) auto-approved; Role B (80) -> approve ('a'); Role C (75) -> skip ('s')
    res = runner.invoke(app, ["review"], input="a\ns\n")
    assert res.exit_code == 0, res.output
    assert repo.count_by_status() == {
        JobStatus.APPROVED: 2,
        JobStatus.SKIPPED: 1,
    }
