"""Boards covered by python-jobspy. LinkedIn is left out of the default sites:
its User Agreement forbids automated access."""

from __future__ import annotations

import logging
import math
from collections.abc import Iterator, Mapping
from datetime import date, datetime

import pandas as pd
from jobspy import scrape_jobs
from jobspy.model import Country

from jobpilot.core.models import JobPosting, SearchCriteria, WorkType

log = logging.getLogger(__name__)

# These sites only work for the countries in JobSpy's own list (the `Country` enum).
_COUNTRY_BOUND_SITES = frozenset({"indeed", "glassdoor"})


def _supported_country(country: str | None) -> str | None:
    """Return the country in the form JobSpy accepts, or None if Indeed/Glassdoor can't use it.

    JobSpy checks `country_indeed` before it scrapes anything. One unsupported value
    (such as "sri lanka" or "worldwide") makes the whole call fail for every site.
    """
    if not country:
        return None
    try:
        return str(Country(country.strip().lower()).value)
    except ValueError:
        return None


class JobSpySource:
    """Searches Indeed, Google Jobs, LinkedIn and other boards through the JobSpy library."""

    name = "jobspy"

    def __init__(self, sites: list[str], min_interval_minutes: int = 0) -> None:
        self._sites = sites  # e.g. ["indeed", "google", "bayt"]
        self.min_interval_minutes = min_interval_minutes

    def fetch(self, criteria: SearchCriteria) -> Iterator[JobPosting]:
        """Yields postings one by one, so a large result never sits in memory twice.

        Runs one search per keyword. If one keyword fails, it is logged and the others still run.
        If the country is not supported by Indeed or Glassdoor, those two are skipped
        (with one warning) so the other sites can still search.
        """
        sites = list(self._sites)
        indeed_country = _supported_country(criteria.country)
        if indeed_country is None:
            skipped = [site for site in sites if site in _COUNTRY_BOUND_SITES]
            if skipped:
                log.warning(
                    "Country %r is not supported by %s; skipping %s for this search.",
                    criteria.country or "worldwide",
                    "/".join(sorted(_COUNTRY_BOUND_SITES)),
                    ", ".join(skipped),
                )
                sites = [site for site in sites if site not in _COUNTRY_BOUND_SITES]
            if not sites:
                log.warning("No usable job sites left for this country; nothing to search.")
                return

        place_name = ", ".join(part for part in (criteria.city.strip(), criteria.country) if part)
        place = f" in {place_name}" if place_name else ""
        for keyword in criteria.keywords:
            try:
                frame = scrape_jobs(  # returns a pandas table of results
                    site_name=sites,
                    search_term=keyword,
                    # Google Jobs reads only this field
                    google_search_term=f"{keyword} jobs{place}",
                    # LinkedIn, Indeed and Google accept a city and country as free text
                    location=place_name or None,
                    # None means "not given": JobSpy skips it instead of rejecting the call.
                    country_indeed=indeed_country,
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


_MONTHS_PER = {"yearly": 1 / 12, "monthly": 1.0, "weekly": 52 / 12, "daily": 22.0, "hourly": 160.0}


def _salary_line(row: Mapping[str, object]) -> str | None:
    """A "Salary (monthly): low-high CUR" line, or None when the board gave no usable pay.

    Pay is converted to a monthly figure so one number can be compared with your minimum.
    The line is added to the description, which is where the salary filter reads it.
    """
    factor = _MONTHS_PER.get((_text(row.get("interval")) or "").lower())
    currency = _text(row.get("currency"))
    amounts: list[int] = []
    for key in ("min_amount", "max_amount"):
        raw = row.get(key)
        if factor is not None and isinstance(raw, int | float) and not math.isnan(raw) and raw > 0:
            amounts.append(round(raw * factor))
    if not amounts or not currency or len(currency) != 3:
        return None
    low, high = min(amounts), max(amounts)
    span = f"{low}-{high}" if high != low else str(low)
    return f"Salary (monthly): {span} {currency.upper()}"


def _to_posting(row: Mapping[str, object]) -> JobPosting:
    """Map one JobSpy result row onto our JobPosting model."""
    emails = _text(row.get("emails"))
    description = _text(row.get("description")) or ""
    salary = _salary_line(row)
    if salary:
        description = f"{description}\n\n{salary}".strip()
    return JobPosting(
        source=f"jobspy:{_text(row.get('site')) or 'unknown'}",
        title=_text(row.get("title")) or "Untitled",
        company=_text(row.get("company")) or "Unknown company",
        description=description,
        location=_text(row.get("location")),
        # Prefer the direct link to the company's page over the job board's link.
        url=_text(row.get("job_url_direct")) or _text(row.get("job_url")),
        emails=[address.strip().lower() for address in emails.split(",") if address.strip()]
        if emails
        else [],
        date_posted=_date(row.get("date_posted")),
    )
