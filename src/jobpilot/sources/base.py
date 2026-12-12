"""Protocol for all job-board sources.

A "source" is anything that can find job postings: a built-in board through
JobSpy, or a custom website. Every source has the same `fetch` method, so the
pipeline does not care where the jobs come from.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from jobpilot.core.models import JobPosting, SearchCriteria


class JobSource(Protocol):
    """A job board or aggregator that yields postings matching SearchCriteria."""

    name: str  # shown in logs and stored on each job, e.g. "jobspy:indeed"

    def fetch(self, criteria: SearchCriteria) -> Iterator[JobPosting]:
        """Yield postings one by one."""
        ...
