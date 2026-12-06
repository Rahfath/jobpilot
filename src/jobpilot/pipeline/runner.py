"""Runs the stages in order. Each stage reads jobs in one status and writes the next,
so any stage can run alone (`jobpilot match`) or resume after a crash."""
from __future__ import annotations

from collections.abc import Iterator

from jobpilot.context import AppContext
from jobpilot.core.models import JobPosting, SearchCriteria
from jobpilot.processing.normalize import build_dedupe_key, normalize_posting
from jobpilot.sources import build_sources


class Pipeline:
    """Orchestrates jobpilot stages around the repository."""

    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx
        self._repo = ctx.repo

    def discover(self, criteria: SearchCriteria) -> int:
        """Fetch postings from all configured sources, normalize, and store unseen ones."""

        def _stream() -> Iterator[JobPosting]:
            for source in build_sources(self._ctx.settings.sources):
                for posting in source.fetch(criteria):
                    yield normalize_posting(posting)

        return self._repo.add_new(_stream(), key_fn=build_dedupe_key)
