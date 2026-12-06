"""Protocol for all job-board sources."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from jobpilot.core.models import JobPosting, SearchCriteria


class JobSource(Protocol):
    """A job board or aggregator that yields postings matching SearchCriteria."""

    name: str

    def fetch(self, criteria: SearchCriteria) -> Iterator[JobPosting]:
        """Yield postings one by one."""
        ...
