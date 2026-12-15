"""Tests for `jobpilot run` full pipeline, last-run persistence, and file locking."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from filelock import FileLock
from typer.testing import CliRunner

from jobpilot.cli.app import app
from jobpilot.cli.wizard import RunAnswers, load_last_run, save_last_run
from jobpilot.core.models import EmailDraft, MatchResult, WorkType

runner = CliRunner()


def test_last_run_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "last_run.json"
    answers = RunAnswers(
        keywords=["python", "backend"],
        country="qatar",
        work_type=WorkType.REMOTE,
        posted_within_days=14,
        min_llm_score=75,
    )
    save_last_run(answers, path)
    loaded = load_last_run(path)
    assert loaded == answers


def test_run_yes_end_to_end_and_lock_conflict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    # These tests script the AI answers one by one, so keep the CV-reading step out of them.
    monkeypatch.setenv("JOBPILOT_SEARCH__USE_CV_KEYWORDS", "false")
    monkeypatch.setenv("JOBPILOT_FILTERS__REQUIRE_RELEVANCE", "false")
    assert runner.invoke(app, ["init"]).exit_code == 0

    profile_dir = tmp_path / "profiles" / "default"
    (profile_dir / "profile.yaml").write_text(
        "name: Jane Doe\nresumes:\n  it: cv_it.pdf\n",
        encoding="utf-8",
    )
    (profile_dir / "cv_it.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "config.yaml").write_text(
        "sending:\n  auto_approve_min_score: 80\n  delay_seconds: [0, 0]\n",
        encoding="utf-8",
    )

    sample_df = pd.DataFrame(
        [
            {
                "site": "indeed",
                "title": "Python Engineer",
                "company": "Acme Corp",
                "description": "Remote role. Send CV to hr@acme.example",
                "location": "Remote",
                "job_url": "https://example.com/1",
                "emails": "hr@acme.example",
            }
        ]
    )
    monkeypatch.setattr("jobpilot.sources.jobspy_source.scrape_jobs", lambda **_k: sample_df)
    monkeypatch.setattr("jobpilot.matching.resumes.extract_pdf_text", lambda _p: "Python CV")

    class _FakeEmbedder:
        model_name = "fake"

        def embed(self, texts: list[str]) -> np.ndarray:
            return np.ones((len(texts), 2), dtype=np.float32)

    class _FakeLLM:
        def structured(self, **_kwargs: object) -> MatchResult:
            return MatchResult(score=90, decision="apply", reason="Strong fit")

        def text(self, **_kwargs: object) -> str:
            return "Excited to apply for Python Engineer at Acme Corp."

    sent_to: list[str] = []

    class _FakeSmtp:
        def send(self, draft: EmailDraft) -> None:
            sent_to.append(draft.to)

    class _FakeMailer:
        def __init__(self, _cfg: object) -> None:
            pass

        @contextmanager
        def session(self):  # type: ignore[no-untyped-def]
            yield _FakeSmtp()

    monkeypatch.setattr(
        "jobpilot.context.AppContext.embedder", property(lambda _s: _FakeEmbedder())
    )
    monkeypatch.setattr("jobpilot.context.AppContext.llm", property(lambda _s: _FakeLLM()))
    monkeypatch.setattr("jobpilot.infra.mailer.Mailer", _FakeMailer)

    res = runner.invoke(app, ["run", "--yes", "--live"])
    assert res.exit_code == 0, res.output
    assert "jobpilot run complete" in res.output
    assert sent_to == ["hr@acme.example"]
    assert (tmp_path / "data" / "applications.xlsx").is_file()

    # Holding the lock blocks a concurrent run
    with FileLock(str(tmp_path / "data" / "jobpilot.lock")):
        blocked = runner.invoke(app, ["run", "--yes"])
        assert blocked.exit_code == 1
        assert "already in progress" in blocked.output
