"""Unit tests for JobSpySource row mapping and error isolation."""

from __future__ import annotations

from datetime import datetime

import pandas as pd
import pytest

from jobpilot.core.models import SearchCriteria, WorkType
from jobpilot.sources.jobspy_source import JobSpySource


def test_jobspy_source_maps_rows_and_isolates_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def fake_scrape_jobs(**kwargs: object) -> pd.DataFrame:
        term = str(kwargs["search_term"])
        calls.append(term)
        if term == "broken":
            raise RuntimeError("429 Too Many Requests")
        return pd.DataFrame(
            [
                {
                    "site": "indeed",
                    "title": "Python Dev",
                    "company": "Acme",
                    "description": "Send CV to hr@acme.com",
                    "location": float("nan"),
                    "job_url_direct": None,
                    "job_url": "https://indeed.com/viewjob?jk=1",
                    "emails": "HR@Acme.com, careers@acme.com",
                    "date_posted": datetime(2026, 12, 1, 9, 30),
                },
                {
                    "site": "google",
                    "title": None,
                    "company": "",
                    "description": None,
                    "location": "Remote",
                    "job_url_direct": "https://company.example/jobs/2",
                    "job_url": "https://google.com/2",
                    "emails": float("nan"),
                    "date_posted": pd.NaT,
                },
            ]
        )

    monkeypatch.setattr("jobpilot.sources.jobspy_source.scrape_jobs", fake_scrape_jobs)

    source = JobSpySource(["indeed", "google"])
    criteria = SearchCriteria(
        keywords=["broken", "python"],
        country="qatar",
        work_type=WorkType.REMOTE,
    )
    postings = list(source.fetch(criteria))

    assert calls == ["broken", "python"]
    assert len(postings) == 2

    first, second = postings
    assert first.source == "jobspy:indeed"
    assert first.location is None
    assert first.url == "https://indeed.com/viewjob?jk=1"
    assert first.emails == ["hr@acme.com", "careers@acme.com"]
    assert str(first.date_posted) == "2026-12-01"

    assert second.title == "Untitled"
    assert second.company == "Unknown company"
    assert second.url == "https://company.example/jobs/2"
    assert second.emails == []
    assert second.date_posted is None
