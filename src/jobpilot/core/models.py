"""Domain models shared by every layer. Pure data: no I/O, no project imports."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class WorkType(StrEnum):
    ANY = "any"  # search setting only
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"  # the posting did not say


class JobStatus(StrEnum):
    NEW = "new"
    FILTERED_OUT = "filtered_out"  # failed a hard rule; the reason is stored
    SCREENED = "screened"  # passed hard rules, waiting for matching
    LOW_MATCH = "low_match"
    MATCHED = "matched"
    DRAFTED = "drafted"
    APPROVED = "approved"
    SENDING = "sending"  # set before the SMTP call; never retried automatically
    APPLIED = "applied"
    SKIPPED = "skipped"  # you chose not to apply
    FAILED = "failed"


class SearchCriteria(BaseModel):
    keywords: list[str] = Field(min_length=1)
    country: str | None = None  # None means worldwide
    work_type: WorkType = WorkType.ANY
    posted_within_days: int = Field(default=7, ge=1, le=60)
    results_per_keyword: int = Field(default=50, ge=1, le=500)

    @field_validator("work_type")
    @classmethod
    def _searchable(cls, value: WorkType) -> WorkType:
        if value is WorkType.UNKNOWN:
            raise ValueError("work_type must be any, remote, hybrid or onsite")
        return value


class JobPosting(BaseModel):
    source: str
    title: str
    company: str
    description: str
    location: str | None = None
    url: str | None = None
    emails: list[str] = Field(default_factory=list)
    date_posted: date | None = None
    work_type: WorkType = WorkType.UNKNOWN


class MatchResult(BaseModel):
    """The exact JSON the LLM must return. Validated before anything trusts it."""

    score: int = Field(ge=0, le=100)
    decision: Literal["apply", "skip"]
    matched_skills: list[str] = Field(default_factory=list, max_length=10)
    missing_skills: list[str] = Field(default_factory=list, max_length=10)
    reason: str = Field(max_length=300)


class EmailDraft(BaseModel):
    to: str
    subject: str
    body: str
    attachment: Path


class CandidateProfile(BaseModel):
    """Candidate metadata and CV variants loaded from `profiles/<name>/profile.yaml`."""

    name: str
    email: str = ""  # used on portal forms; falls back to the SMTP user
    phone: str = ""
    linkedin: str = ""
    signature: str = ""
    salary_policy: str = "open_to_discussion"
    resumes: dict[str, Path] = Field(default_factory=dict)


class JobRecord(BaseModel):
    """Typed database record returned by the repository; hides SQLAlchemy internals."""

    id: int
    dedupe_key: str
    posting: JobPosting
    status: JobStatus
    status_reason: str | None = None
    cv_variant: str | None = None
    embed_score: float | None = None
    match_score: int | None = None
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    match_reason: str | None = None
    draft: EmailDraft | None = None
    my_status: str | None = None
    notes: str | None = None
    created_at: datetime
    updated_at: datetime
    applied_at: datetime | None = None
