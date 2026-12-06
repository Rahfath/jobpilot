"""Data access layer: all database queries live here and return domain records."""
from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Iterable
from datetime import UTC, datetime

from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from jobpilot.core.models import JobPosting, JobRecord, JobStatus, WorkType
from jobpilot.infra.tables import JobRow


def _default_dedupe_key(posting: JobPosting) -> str:
    """Fallback deterministic key from company + title + email or URL."""
    contact = posting.emails[0].lower() if posting.emails else (posting.url or "").strip().lower()
    raw = f"{posting.company.strip().casefold()}|{posting.title.strip().casefold()}|{contact}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _to_row(posting: JobPosting, dedupe_key: str) -> JobRow:
    return JobRow(
        dedupe_key=dedupe_key,
        source=posting.source,
        title=posting.title,
        company=posting.company,
        description=posting.description,
        location=posting.location,
        url=posting.url,
        emails_json=json.dumps(posting.emails),
        date_posted=posting.date_posted,
        work_type=posting.work_type.value,
        status=JobStatus.NEW.value,
    )


def _to_record(row: JobRow) -> JobRecord:
    emails: list[str] = json.loads(row.emails_json) if row.emails_json else []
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
    return JobRecord(
        id=row.id,
        dedupe_key=row.dedupe_key,
        posting=posting,
        status=JobStatus(row.status),
        status_reason=row.status_reason,
        created_at=row.created_at,
        updated_at=row.updated_at,
        applied_at=row.applied_at,
    )


class JobRepository:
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
        """Insert a posting if its dedupe key has not been seen before."""
        key = dedupe_key or _default_dedupe_key(posting)
        row = _to_row(posting, key)
        with self._session_factory() as session:
            session.add(row)
            try:
                session.commit()
                return True
            except IntegrityError:
                session.rollback()
                return False

    def add_new(
        self,
        postings: Iterable[JobPosting],
        *,
        key_fn: Callable[[JobPosting], str] | None = None,
        batch_size: int = 50,
    ) -> int:
        """Insert only unseen postings in batches and return the count added."""
        compute_key = key_fn or _default_dedupe_key
        added = 0
        seen_in_batch: set[str] = set()
        batch: list[JobRow] = []

        def flush(rows: list[JobRow]) -> int:
            if not rows:
                return 0
            inserted = 0
            with self._session_factory() as session:
                for row in rows:
                    try:
                        with session.begin_nested():
                            session.add(row)
                            session.flush()
                        inserted += 1
                    except IntegrityError:
                        pass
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

        added += flush(batch)
        return added

    def list_by_status(self, status: JobStatus, limit: int | None = None) -> list[JobRecord]:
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
        with self._session_factory() as session:
            row = session.get(JobRow, job_id)
            if row is None:
                return
            row.status = status.value
            row.status_reason = reason
            row.updated_at = datetime.now(UTC)
            session.commit()

    def count_by_status(self) -> dict[JobStatus, int]:
        with self._session_factory() as session:
            rows = session.execute(
                select(JobRow.status, func.count(JobRow.id)).group_by(JobRow.status)
            ).all()
            return {JobStatus(status): int(count) for status, count in rows}
