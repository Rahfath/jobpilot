"""Boards covered by python-jobspy. LinkedIn is left out of the default sites:
its User Agreement forbids automated access."""

from __future__ import annotations

import logging
import math
from collections.abc import Iterator, Mapping
from datetime import date, datetime

import pandas as pd
from jobspy import scrape_jobs

from jobpilot.core.models import JobPosting, SearchCriteria, WorkType

log = logging.getLogger(__name__)


class JobSpySource:
    """Searches Indeed, Google Jobs and other boards through the JobSpy library."""

    name = "jobspy"

    def __init__(self, sites: list[str]) -> None:
        self._sites = sites  # e.g. ["indeed", "google", "bayt"]

    def fetch(self, criteria: SearchCriteria) -> Iterator[JobPosting]:
        """Yields postings one by one, so a large result never sits in memory twice.

        Runs one search per keyword. If one keyword fails, it is logged and the others still run.
        """
        place = f" in {criteria.country}" if criteria.country else ""
        for keyword in criteria.keywords:
            try:
                frame = scrape_jobs(  # returns a pandas table of results
                    site_name=self._sites,
                    search_term=keyword,
                    # Google Jobs reads only this field
                    google_search_term=f"{keyword} jobs{place}",
                    location=criteria.country,
                    country_indeed=criteria.country or "worldwide",
                    is_remote=criteria.work_type is WorkType.REMOTE,
                    hours_old=criteria.posted_within_days * 24,  # the library takes hours
                    results_wanted=criteria.results_per_keyword,
                    description_format="markdown",
                )
            except Exception:  # a blocked board or bad keyword must not end the whole run
                log.exception("JobSpy failed for keyword %r", keyword)
                continue
            for row in frame.to_dict("records"):  # one dictionary per job
                yield _to_posting(row)


def _text(value: object) -> str | None:
    """pandas marks empty cells as NaN; treat those and blank strings as missing."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return str(value).strip() or None


def _date(value: object) -> date | None:
    """Turn a pandas date value into a plain Python date, or None if it is missing."""
    if not isinstance(value, date) or pd.isna(value):  # pd.isna also catches NaT
        return None
    return value.date() if isinstance(value, datetime) else value


def _to_posting(row: Mapping[str, object]) -> JobPosting:
    """Map one JobSpy result row onto our JobPosting model."""
    emails = _text(row.get("emails"))
    return JobPosting(
        source=f"jobspy:{_text(row.get('site')) or 'unknown'}",
        title=_text(row.get("title")) or "Untitled",
        company=_text(row.get("company")) or "Unknown company",
        description=_text(row.get("description")) or "",
        location=_text(row.get("location")),
        # Prefer the direct link to the company's page over the job board's link.
        url=_text(row.get("job_url_direct")) or _text(row.get("job_url")),
        emails=[address.strip().lower() for address in emails.split(",") if address.strip()]
        if emails
        else [],
        date_posted=_date(row.get("date_posted")),
    )
