"""Sends approved drafts. Safe by design: dry-run default, rolling daily cap, no double sends."""

from __future__ import annotations

import logging
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from jobpilot.core.config import SendingSettings
from jobpilot.core.models import JobStatus
from jobpilot.infra.mailer import Mailer, MailError
from jobpilot.infra.repository import JobRepository

log = logging.getLogger(__name__)


@dataclass
class SendReport:
    """Counts shown in the summary at the end of a send."""

    sent: int = 0
    failed: int = 0
    previewed: int = 0  # jobs listed in dry-run mode


class EmailApplier:
    """Delivers approved email drafts within daily cap and spacing limits."""

    def __init__(self, mailer: Mailer, repo: JobRepository, cfg: SendingSettings) -> None:
        self._mailer = mailer
        self._repo = repo
        self._cfg = cfg

    def send_approved(
        self,
        *,
        live: bool,
        max_count: int | None = None,
        stop_event: threading.Event | None = None,
        on_wait: Callable[[float], None] | None = None,
    ) -> SendReport:
        """Send (or, when live is False, preview) approved drafts.

        The number sent is limited by the daily cap, minus what was already
        sent in the last 24 hours, and by max_count if given.
        """
        report = SendReport()
        budget = self._cfg.daily_cap - self._repo.count_applied_since(hours=24)
        if max_count is not None:
            budget = min(budget, max_count)
        if budget <= 0:
            log.warning("Daily cap of %d reached; nothing sent.", self._cfg.daily_cap)
            return report

        jobs = self._repo.list_approved(limit=budget)
        if not live:
            # Dry run: log what would be sent and stop here.
            for job in jobs:
                if job.draft is None:
                    continue
                log.info(
                    "[dry-run] %s | %s -> %s", job.posting.company, job.posting.title, job.draft.to
                )
            report.previewed = len(jobs)
            return report

        if not jobs:
            return report

        sent_any = False
        for job in jobs:
            if job.draft is None:
                continue
            if sent_any:  # wait before every send except the first
                delay = random.uniform(*self._cfg.delay_seconds)
                if stop_event is not None:
                    if stop_event.wait(delay):
                        break  # stopped; remaining jobs stay approved
                else:
                    time.sleep(delay)
                if on_wait is not None:
                    on_wait(delay)
            # A fresh login per email: a connection left idle during the wait above can be
            # dropped by the mail server.
            with self._mailer.session() as smtp:
                # Saved as SENDING before the email leaves, so a crash cannot cause a second send.
                self._repo.set_status(job.id, JobStatus.SENDING)
                try:
                    smtp.send(job.draft)
                except MailError as error:
                    self._repo.set_status(job.id, JobStatus.FAILED, reason=str(error))
                    report.failed += 1
                    sent_any = True
                    continue
                self._repo.mark_applied(job.id)
                report.sent += 1
                sent_any = True
        return report
