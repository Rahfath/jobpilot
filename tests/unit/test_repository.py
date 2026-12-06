"""Unit tests for SQLite WAL database and JobRepository."""

from __future__ import annotations

from pathlib import Path

from jobpilot.core.models import JobPosting, JobStatus, WorkType
from jobpilot.infra.db import create_session_factory
from jobpilot.infra.repository import JobRepository


def test_sqlite_wal_and_dedupe(tmp_path: Path) -> None:
    db_path = tmp_path / "data" / "jobpilot.db"
    repo = JobRepository(create_session_factory(f"sqlite:///{db_path}"))

    assert repo.ping() is True
    assert repo.journal_mode().lower() == "wal"

    posting = JobPosting(
        source="jobspy:indeed",
        title="Python Developer",
        company="Acme Corp",
        description="Apply to jobs@acme.example",
        emails=["jobs@acme.example"],
        work_type=WorkType.REMOTE,
    )
    assert repo.add_if_new(posting) is True
    assert repo.add_if_new(posting) is False

    new_jobs = repo.list_by_status(JobStatus.NEW)
    assert len(new_jobs) == 1
    assert new_jobs[0].posting.title == "Python Developer"

    repo.set_status(new_jobs[0].id, JobStatus.FILTERED_OUT, reason="no apply email")
    counts = repo.count_by_status()
    assert counts == {JobStatus.FILTERED_OUT: 1}
