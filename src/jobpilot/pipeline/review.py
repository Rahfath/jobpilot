"""Shared review and history-note actions used by both the CLI and the UI."""

from __future__ import annotations

from jobpilot.core.models import JobStatus
from jobpilot.infra.repository import JobRepository


def approve_job(repo: JobRepository, job_id: int) -> None:
    """Move a drafted job to APPROVED so it is queued for sending."""
    repo.set_status(job_id, JobStatus.APPROVED)


def edit_draft(repo: JobRepository, job_id: int, *, subject: str, body: str) -> None:
    """Update a draft's subject and body."""
    repo.update_draft(job_id, subject=subject, body=body)


def skip_job(repo: JobRepository, job_id: int, *, reason: str = "skipped in review") -> None:
    """Mark a job as SKIPPED so it will not be sent."""
    repo.set_status(job_id, JobStatus.SKIPPED, reason=reason)


def update_history_notes(
    repo: JobRepository,
    job_id: int,
    *,
    my_status: str | None,
    notes: str | None,
) -> None:
    """Save user-editable My status and Notes for a job."""
    clean_status = my_status.strip() if my_status else None
    clean_notes = notes.strip() if notes else None
    repo.update_user_notes({job_id: (clean_status or None, clean_notes or None)})
