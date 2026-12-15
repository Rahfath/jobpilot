"""Data access layer: all database queries live here and return domain records.

Other code never writes SQL or touches JobRow directly. It calls methods on
JobRepository, which hands back JobRecord objects.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from jobpilot.core.models import (
    EmailDraft,
    JobPosting,
    JobRecord,
    JobStatus,
    MatchResult,
    WorkType,
)
from jobpilot.infra.tables import JobRow


def _default_dedupe_key(posting: JobPosting) -> str:
    """Fallback deterministic key from company + title + email or URL.

    The same job found twice gives the same key, so the database rejects the duplicate.
    The key is a SHA-256 hash, so it is always the same length.
    """
    contact = posting.emails[0].lower() if posting.emails else (posting.url or "").strip().lower()
    raw = f"{posting.company.strip().casefold()}|{posting.title.strip().casefold()}|{contact}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _to_row(posting: JobPosting, dedupe_key: str) -> JobRow:
    """Convert a JobPosting into a new database row with status NEW."""
    return JobRow(
        dedupe_key=dedupe_key,
        source=posting.source,
        title=posting.title,
        company=posting.company,
        description=posting.description,
        location=posting.location,
        url=posting.url,
        emails_json=json.dumps(posting.emails),  # lists are stored as JSON text
        date_posted=posting.date_posted,
        work_type=posting.work_type.value,
        status=JobStatus.NEW.value,
    )


def _to_record(row: JobRow) -> JobRecord:
    """Convert a database row into a JobRecord, rebuilding the posting and draft."""
    emails: list[str] = json.loads(row.emails_json) if row.emails_json else []
    matched_skills: list[str] = (
        json.loads(row.matched_skills_json) if row.matched_skills_json else []
    )
    missing_skills: list[str] = (
        json.loads(row.missing_skills_json) if row.missing_skills_json else []
    )
    posting = JobPosting(
        source=row.source,
        title=row.title,
        company=row.company,
        description=row.description,
        location=row.location,
        url=row.url,
        emails=emails,
        date_posted=row.date_posted,
        work_type=WorkType(row.work_type),
    )
    # A draft exists only when all four of its fields were saved.
    draft: EmailDraft | None = None
    if row.draft_to and row.draft_subject and row.draft_body and row.draft_attachment:
        draft = EmailDraft(
            to=row.draft_to,
            subject=row.draft_subject,
            body=row.draft_body,
            attachment=Path(row.draft_attachment),
        )
    return JobRecord(
        id=row.id,
        dedupe_key=row.dedupe_key,
        posting=posting,
        status=JobStatus(row.status),
        status_reason=row.status_reason,
        cv_variant=row.cv_variant,
        embed_score=row.embed_score,
        match_score=row.match_score,
        matched_skills=matched_skills,
        missing_skills=missing_skills,
        match_reason=row.match_reason,
        draft=draft,
        my_status=row.my_status,
        notes=row.notes,
        created_at=row.created_at,
        updated_at=row.updated_at,
        applied_at=row.applied_at,
    )


class JobRepository:
    """Every read and write of the jobs table goes through this class.

    Each method opens its own short session, does one job, and closes it.
    """

    def __init__(self, session_factory: sessionmaker[Session]) -> None:
        self._session_factory = session_factory

    def ping(self) -> bool:
        """Verify database connectivity."""
        with self._session_factory() as session:
            result = session.execute(text("SELECT 1")).scalar_one()
            return bool(result == 1)

    def journal_mode(self) -> str:
        """Return the active SQLite journal mode (or 'n/a' for non-SQLite)."""
        with self._session_factory() as session:
            bind = session.get_bind()
            if bind.dialect.name != "sqlite":
                return "n/a"
            mode = session.execute(text("PRAGMA journal_mode;")).scalar_one()
            return str(mode)

    def add_if_new(self, posting: JobPosting, dedupe_key: str | None = None) -> bool:
        """Insert a posting if its dedupe key has not been seen before.

        Returns True if it was inserted, False if it already existed.
        """
        key = dedupe_key or _default_dedupe_key(posting)
        row = _to_row(posting, key)
        with self._session_factory() as session:
            session.add(row)
            try:
                session.commit()
                return True
            except IntegrityError:  # the unique dedupe_key already exists
                session.rollback()
                return False

    def add_new(
        self,
        postings: Iterable[JobPosting],
        *,
        key_fn: Callable[[JobPosting], str] | None = None,
        batch_size: int = 50,
    ) -> int:
        """Insert only unseen postings in batches and return the count added.

        Duplicates inside the same batch are skipped in memory first; duplicates
        from earlier runs are rejected by the database's unique key.
        """
        compute_key = key_fn or _default_dedupe_key
        added = 0
        seen_in_batch: set[str] = set()
        batch: list[JobRow] = []

        def flush(rows: list[JobRow]) -> int:
            """Write one batch. Each row has a savepoint, so a bad row cannot undo the rest."""
            if not rows:
                return 0
            inserted = 0
            with self._session_factory() as session:
                for row in rows:
                    try:
                        with session.begin_nested():  # savepoint for this row
                            session.add(row)
                            session.flush()
                        inserted += 1
                    except IntegrityError:
                        pass  # already in the database; skip it
                session.commit()
            return inserted

        for posting in postings:
            key = compute_key(posting)
            if key in seen_in_batch:
                continue
            seen_in_batch.add(key)
            batch.append(_to_row(posting, key))
            if len(batch) >= batch_size:
                added += flush(batch)
                batch.clear()
                seen_in_batch.clear()

        added += flush(batch)  # write whatever is left over
        return added

    def list_by_status(self, status: JobStatus, limit: int | None = None) -> list[JobRecord]:
        """Return jobs in one pipeline stage, oldest first."""
        with self._session_factory() as session:
            stmt = select(JobRow).where(JobRow.status == status.value).order_by(JobRow.id.asc())
            if limit is not None:
                stmt = stmt.limit(limit)
            rows = session.scalars(stmt).all()
            return [_to_record(row) for row in rows]

    def set_status(
        self,
        job_id: int,
        status: JobStatus,
        *,
        reason: str | None = None,
    ) -> None:
        """Change a job's stage and record why (the reason is shown in `jobpilot status`)."""
        with self._session_factory() as session:
            row = session.get(JobRow, job_id)
            if row is None:
                return
            row.status = status.value
            row.status_reason = reason
            row.updated_at = datetime.now(UTC)
            session.commit()

    def count_by_status(self) -> dict[JobStatus, int]:
        """Count jobs per stage, for the summary in `jobpilot status`."""
        with self._session_factory() as session:
            rows = session.execute(
                select(JobRow.status, func.count(JobRow.id)).group_by(JobRow.status)
            ).all()
            return {JobStatus(status): int(count) for status, count in rows}

    def funnel_counts(self) -> dict[str, int]:
        """How many jobs reached each step, to show where the work (and AI cost) goes.

        found -> filtered out (free rules) -> dropped by CV similarity (free) -> scored by the AI
        (costs money) -> matched. Jobs still waiting for matching are counted as `waiting`.
        """
        with self._session_factory() as session:
            rows = session.execute(
                select(
                    JobRow.status, func.count(JobRow.id), func.count(JobRow.match_score)
                ).group_by(JobRow.status)
            ).all()
        by_status = {JobStatus(status): (int(total), int(scored)) for status, total, scored in rows}

        def total(*statuses: JobStatus) -> int:
            return sum(by_status.get(status, (0, 0))[0] for status in statuses)

        low_total, low_scored = by_status.get(JobStatus.LOW_MATCH, (0, 0))
        return {
            "found": sum(count for count, _ in by_status.values()),
            "filtered_out": total(JobStatus.FILTERED_OUT),
            "similarity_dropped": low_total - low_scored,
            "ai_scored": sum(scored for _, scored in by_status.values()),
            "matched": total(
                JobStatus.MATCHED,
                JobStatus.DRAFTED,
                JobStatus.APPROVED,
                JobStatus.SENDING,
                JobStatus.APPLIED,
            ),
            "waiting": total(JobStatus.NEW, JobStatus.SCREENED),
        }

    def companies_applied_since(self, *, days: int) -> set[str]:
        """Return casefolded company names applied to within the last N days."""
        if days <= 0:
            return set()
        cutoff = datetime.now(UTC) - timedelta(days=days)
        with self._session_factory() as session:
            stmt = select(JobRow.company).where(
                JobRow.status == JobStatus.APPLIED.value,
                JobRow.applied_at.is_not(None),
                JobRow.applied_at >= cutoff,
            )
            return {name.casefold() for name in session.scalars(stmt).all()}

    def update_posting_enrichment(self, job_id: int, posting: JobPosting) -> None:
        """Persist extracted emails and work type on an existing job row."""
        with self._session_factory() as session:
            row = session.get(JobRow, job_id)
            if row is None:
                return
            row.emails_json = json.dumps(posting.emails)
            row.work_type = posting.work_type.value
            row.updated_at = datetime.now(UTC)
            session.commit()

    def save_match_result(
        self,
        job_id: int,
        *,
        status: JobStatus,
        cv_variant: str,
        embed_score: float,
        match_result: MatchResult | None = None,
        reason: str | None = None,
    ) -> None:
        """Persist embedding pre-score and optional LLM match verdict.

        The AI fields are only written when a verdict exists. Jobs that were
        dropped before the AI step never get them.
        """
        with self._session_factory() as session:
            row = session.get(JobRow, job_id)
            if row is None:
                return
            row.status = status.value
            row.status_reason = reason
            row.cv_variant = cv_variant
            row.embed_score = embed_score
            if match_result is not None:
                row.match_score = match_result.score
                row.matched_skills_json = json.dumps(match_result.matched_skills)
                row.missing_skills_json = json.dumps(match_result.missing_skills)
                row.match_reason = match_result.reason
            row.updated_at = datetime.now(UTC)
            session.commit()

    def save_draft(
        self,
        job_id: int,
        draft: EmailDraft,
        *,
        status: JobStatus = JobStatus.DRAFTED,
    ) -> None:
        """Persist a drafted application email and update job status."""
        with self._session_factory() as session:
            row = session.get(JobRow, job_id)
            if row is None:
                return
            row.draft_to = draft.to
            row.draft_subject = draft.subject
            row.draft_body = draft.body
            row.draft_attachment = str(draft.attachment)
            row.status = status.value
            row.status_reason = None
            row.updated_at = datetime.now(UTC)
            session.commit()

    def update_draft(self, job_id: int, *, subject: str, body: str) -> None:
        """Update subject and body after manual editing during review."""
        with self._session_factory() as session:
            row = session.get(JobRow, job_id)
            if row is None:
                return
            row.draft_subject = subject
            row.draft_body = body
            row.updated_at = datetime.now(UTC)
            session.commit()

    def list_approved(self, limit: int | None = None) -> list[JobRecord]:
        """Return approved jobs that have a complete email draft."""
        with self._session_factory() as session:
            stmt = (
                select(JobRow)
                .where(
                    JobRow.status == JobStatus.APPROVED.value,
                    JobRow.draft_to.is_not(None),
                    JobRow.draft_subject.is_not(None),
                    JobRow.draft_body.is_not(None),
                    JobRow.draft_attachment.is_not(None),
                )
                .order_by(JobRow.id.asc())
            )
            if limit is not None:
                stmt = stmt.limit(limit)
            return [_to_record(row) for row in session.scalars(stmt).all()]

    def count_applied_since(self, *, hours: int) -> int:
        """Count applications sent within the rolling N-hour window (used for the daily cap)."""
        cutoff = datetime.now(UTC) - timedelta(hours=hours)
        with self._session_factory() as session:
            stmt = select(func.count(JobRow.id)).where(
                JobRow.status == JobStatus.APPLIED.value,
                JobRow.applied_at.is_not(None),
                JobRow.applied_at >= cutoff,
            )
            return int(session.scalar(stmt) or 0)

    def mark_applied(self, job_id: int) -> None:
        """Mark a job as applied with the current UTC timestamp."""
        now = datetime.now(UTC)
        with self._session_factory() as session:
            row = session.get(JobRow, job_id)
            if row is None:
                return
            row.status = JobStatus.APPLIED.value
            row.status_reason = None
            row.applied_at = now
            row.updated_at = now
            session.commit()

    def list_all(self) -> list[JobRecord]:
        """Return all job records ordered by newest first."""
        with self._session_factory() as session:
            stmt = select(JobRow).order_by(JobRow.id.desc())
            return [_to_record(row) for row in session.scalars(stmt).all()]

    def update_user_notes(
        self,
        updates: dict[int, tuple[str | None, str | None]],
    ) -> int:
        """Persist My status and Notes read back from applications.xlsx.

        Only rows whose values actually changed are written. Returns how many changed.
        """
        if not updates:
            return 0
        changed = 0
        now = datetime.now(UTC)
        with self._session_factory() as session:
            for job_id, (my_status, notes) in updates.items():
                row = session.get(JobRow, job_id)
                if row is None:
                    continue
                if row.my_status != my_status or row.notes != notes:
                    row.my_status = my_status
                    row.notes = notes
                    row.updated_at = now
                    changed += 1
            session.commit()
        return changed
