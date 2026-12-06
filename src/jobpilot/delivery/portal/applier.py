"""Semi-automatic portal applying: fill the form, pause for you, then submit on Enter."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass

from jobpilot.core.errors import PortalError
from jobpilot.core.models import JobRecord, JobStatus
from jobpilot.delivery.portal.base import FormPage, PortalAdapter, PortalApplication
from jobpilot.infra.repository import JobRepository

log = logging.getLogger(__name__)

OpenPage = Callable[[str], AbstractContextManager[FormPage]]
Confirm = Callable[[JobRecord], str]  # returns "submit", "skip" or "quit"


@dataclass
class PortalReport:
    applied: int = 0
    skipped: int = 0
    failed: int = 0
    unsupported: int = 0


def pick_adapter(adapters: Sequence[PortalAdapter], url: str) -> PortalAdapter | None:
    return next((a for a in adapters if a.can_handle(url)), None)


class PortalApplier:
    def __init__(
        self,
        adapters: Sequence[PortalAdapter],
        repo: JobRepository,
        open_page: OpenPage,
        confirm: Confirm,
    ) -> None:
        self._adapters = adapters
        self._repo = repo
        self._open_page = open_page
        self._confirm = confirm

    def apply(
        self,
        jobs: Sequence[JobRecord],
        build_application: Callable[[JobRecord], PortalApplication],
    ) -> PortalReport:
        report = PortalReport()
        for job in jobs:
            url = job.posting.url
            adapter = pick_adapter(self._adapters, url) if url else None
            if url is None or adapter is None:
                report.unsupported += 1
                continue
            try:
                application = build_application(job)
                with self._open_page(adapter.name) as page:
                    page.goto(adapter.apply_url(url))
                    adapter.fill(page, application)
                    decision = self._confirm(job)
                    if decision == "quit":
                        break
                    if decision != "submit":
                        self._repo.set_status(job.id, JobStatus.SKIPPED, reason="skipped in portal")
                        report.skipped += 1
                        continue
                    # Marked before the click so a crash can never lead to a second submission.
                    self._repo.set_status(job.id, JobStatus.SENDING)
                    adapter.submit(page)
                self._repo.mark_applied(job.id)
                report.applied += 1
            except PortalError as error:
                log.warning("Portal apply failed for job %d: %s", job.id, error)
                self._repo.set_status(job.id, JobStatus.FAILED, reason=f"Portal error: {error}")
                report.failed += 1
            except Exception as error:  # browser crash, timeout: contain it to this job
                log.exception("Portal apply crashed for job %d", job.id)
                self._repo.set_status(job.id, JobStatus.FAILED, reason=f"Portal error: {error}")
                report.failed += 1
        return report
