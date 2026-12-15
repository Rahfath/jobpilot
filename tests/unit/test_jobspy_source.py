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


def _capture_scrape(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Replace scrape_jobs with a fake that records its arguments and returns one job."""
    calls: list[dict[str, object]] = []

    def fake_scrape_jobs(**kwargs: object) -> pd.DataFrame:
        calls.append(kwargs)
        return pd.DataFrame(
            [{"site": "linkedin", "title": "Dev", "company": "Acme", "job_url": "https://x/1"}]
        )

    monkeypatch.setattr("jobpilot.sources.jobspy_source.scrape_jobs", fake_scrape_jobs)
    return calls


def test_unsupported_country_with_linkedin_only_passes_no_country_indeed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _capture_scrape(monkeypatch)

    criteria = SearchCriteria(keywords=["developer"], country="sri lanka")
    postings = list(JobSpySource(["linkedin"]).fetch(criteria))

    assert len(postings) == 1
    assert calls[0]["site_name"] == ["linkedin"]
    assert calls[0]["location"] == "sri lanka"
    assert calls[0]["country_indeed"] is None  # JobSpy ignores None, so it cannot reject the call


def test_unsupported_country_drops_indeed_and_glassdoor(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    calls = _capture_scrape(monkeypatch)

    criteria = SearchCriteria(keywords=["developer", "designer"])  # worldwide
    postings = list(JobSpySource(["indeed", "glassdoor", "linkedin"]).fetch(criteria))

    assert len(postings) == 2
    assert [call["site_name"] for call in calls] == [["linkedin"], ["linkedin"]]
    warnings = [r for r in caplog.records if "skipping indeed, glassdoor" in r.getMessage()]
    assert len(warnings) == 1  # one warning per search, not one per keyword


def test_unsupported_country_with_only_indeed_makes_no_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _capture_scrape(monkeypatch)

    criteria = SearchCriteria(keywords=["developer"], country="sri lanka")

    assert list(JobSpySource(["indeed"]).fetch(criteria)) == []
    assert calls == []


def test_supported_country_is_passed_to_jobspy(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = _capture_scrape(monkeypatch)

    criteria = SearchCriteria(keywords=["developer"], country="Qatar")
    list(JobSpySource(["indeed", "linkedin"]).fetch(criteria))

    assert calls[0]["site_name"] == ["indeed", "linkedin"]
    assert calls[0]["country_indeed"] == "qatar"


def test_city_is_combined_with_country_and_salary_is_added_to_the_description(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []

    def fake_scrape_jobs(**kwargs: object) -> pd.DataFrame:
        calls.append(dict(kwargs))
        return pd.DataFrame(
            [
                {
                    "site": "linkedin",
                    "title": "Dev",
                    "company": "Acme",
                    "description": "Great role",
                    "min_amount": 1200000.0,
                    "max_amount": 1800000.0,
                    "currency": "LKR",
                    "interval": "yearly",
                },
                {
                    "site": "linkedin",
                    "title": "No pay",
                    "company": "Acme",
                    "description": "Nothing stated",
                    "min_amount": float("nan"),
                    "max_amount": float("nan"),
                    "currency": float("nan"),
                    "interval": float("nan"),
                },
            ]
        )

    monkeypatch.setattr("jobpilot.sources.jobspy_source.scrape_jobs", fake_scrape_jobs)
    criteria = SearchCriteria(keywords=["dev"], country="sri lanka", city="Colombo")
    postings = list(JobSpySource(["linkedin"]).fetch(criteria))

    assert calls[0]["location"] == "Colombo, sri lanka"
    assert calls[0]["google_search_term"] == "dev jobs in Colombo, sri lanka"
    assert postings[0].description.endswith("Salary (monthly): 100000-150000 LKR")
    assert "Salary" not in postings[1].description
