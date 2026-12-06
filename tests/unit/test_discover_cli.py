"""Tests for `jobpilot discover` idempotency and CLI flags."""

from __future__ import annotations

from pathlib import Path

import pandas as pd
import pytest
from typer.testing import CliRunner

from jobpilot.cli.app import app
from jobpilot.core.config import load_settings
from jobpilot.core.models import JobStatus
from jobpilot.infra.db import create_session_factory
from jobpilot.infra.repository import JobRepository

runner = CliRunner()


def test_discover_is_idempotent_on_repeat_runs(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(app, ["init"]).exit_code == 0

    sample_df = pd.DataFrame(
        [
            {
                "site": "indeed",
                "title": "Backend Engineer",
                "company": "Acme Ltd",
                "description": "Email jobs@acme.com",
                "location": "Doha",
                "job_url": "https://indeed.com/1",
                "emails": "jobs@acme.com",
            },
            {
                "site": "google",
                "title": "Frontend Engineer",
                "company": "Beta Co",
                "description": "Apply online",
                "location": "Remote",
                "job_url": "https://beta.example/jobs/2",
                "emails": None,
            },
        ]
    )

    monkeypatch.setattr(
        "jobpilot.sources.jobspy_source.scrape_jobs",
        lambda **_kwargs: sample_df,
    )

    args = [
        "discover",
        "-k",
        "engineer",
        "--country",
        "qatar",
        "--work-type",
        "remote",
        "--days",
        "7",
    ]
    first = runner.invoke(app, args)
    assert first.exit_code == 0, first.output
    assert "New jobs added" in first.output

    settings = load_settings()
    repo = JobRepository(create_session_factory(settings.database_url))
    assert repo.count_by_status() == {JobStatus.NEW: 2}

    second = runner.invoke(app, args)
    assert second.exit_code == 0, second.output
    assert repo.count_by_status() == {JobStatus.NEW: 2}
