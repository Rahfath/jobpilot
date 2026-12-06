"""Sends approved drafts. Safe by design: dry-run default, rolling daily cap, no double sends."""

from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass

from jobpilot.core.config import SendingSettings
from jobpilot.core.models import JobStatus
from jobpilot.infra.mailer import Mailer, MailError
from jobpilot.infra.repository import JobRepository

log = logging.getLogger(__name__)


@dataclass
class SendReport:
    sent: int = 0
    failed: int = 0
    previewed: int = 0


class EmailApplier:
    """Delivers approved email drafts within daily cap and spacing limits."""

    def __init__(self, mailer: Mailer, repo: JobRepository, cfg: SendingSettings) -> None:
        self._mailer = mailer
        self._repo = repo
        self._cfg = cfg

    def send_approved(self, *, live: bool, max_count: int | None = None) -> SendReport:
        report = SendReport()
        budget = self._cfg.daily_cap - self._repo.count_applied_since(hours=24)
        if max_count is not None:
            budget = min(budget, max_count)
        if budget <= 0:
            log.warning("Daily cap of %d reached; nothing sent.", self._cfg.daily_cap)
            return report

        jobs = self._repo.list_approved(limit=budget)
        if not live:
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

        with self._mailer.session() as smtp:  # one login for the whole batch
            for position, job in enumerate(jobs):
                if job.draft is None:
                    continue
                if position:  # spacing between sends keeps Gmail from flagging the account
                    time.sleep(random.uniform(*self._cfg.delay_seconds))
                self._repo.set_status(job.id, JobStatus.SENDING)  # committed first, no double send
                try:
                    smtp.send(job.draft)
                except MailError as error:
                    self._repo.set_status(job.id, JobStatus.FAILED, reason=str(error))
                    report.failed += 1
                    continue
                self._repo.mark_applied(job.id)
                report.sent += 1
        return report
