"""SQLAlchemy ORM table definitions.

One table, `jobs`, holds one row per job. Lists (emails, skills) are stored
as JSON text, because SQLite has no list type.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

from sqlalchemy import Date, DateTime, Float, Integer, String, Text
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from jobpilot.core.models import JobStatus, WorkType


def _utcnow() -> datetime:
    """Current time in UTC. Used as the default for timestamp columns."""
    return datetime.now(UTC)


class Base(DeclarativeBase):
    """Base class for all SQLAlchemy models."""


class JobRow(Base):
    """One row in the `jobs` table: a job plus everything the pipeline learns about it."""

    __tablename__ = "jobs"

    # --- The posting itself, as found on the job board ---
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    dedupe_key: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(64), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    company: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    location: Mapped[str | None] = mapped_column(String(255), nullable=True)
    url: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    emails_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    date_posted: Mapped[date | None] = mapped_column(Date, nullable=True)
    work_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=WorkType.UNKNOWN.value
    )

    # --- Where the job is in the pipeline ---
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default=JobStatus.NEW.value, index=True
    )
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- Matching results ---
    cv_variant: Mapped[str | None] = mapped_column(String(64), nullable=True)
    embed_score: Mapped[float | None] = mapped_column(Float, nullable=True)
    match_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    matched_skills_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    missing_skills_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    match_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- The drafted email ---
    draft_to: Mapped[str | None] = mapped_column(String(255), nullable=True)
    draft_subject: Mapped[str | None] = mapped_column(String(512), nullable=True)
    draft_body: Mapped[str | None] = mapped_column(Text, nullable=True)
    draft_attachment: Mapped[str | None] = mapped_column(String(512), nullable=True)

    # --- Your own notes, edited in the Excel file ---
    my_status: Mapped[str | None] = mapped_column(String(128), nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- Timestamps ---
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
    applied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
