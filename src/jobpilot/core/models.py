"""Domain models shared by every layer. Pure data: no I/O, no project imports."""

from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator

# Seniority and employment type a job can be filtered by (empty selection = any).
JobLevel = Literal["intern", "junior", "mid", "senior"]
JobType = Literal["full_time", "part_time", "contract", "internship"]
JOB_LEVELS: tuple[str, ...] = ("intern", "junior", "mid", "senior")
JOB_TYPES: tuple[str, ...] = ("full_time", "part_time", "contract", "internship")


class WorkType(StrEnum):
    """Where the work happens: remote, hybrid, onsite, or not stated."""

    ANY = "any"  # search setting only: "show me every type"
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"  # the posting did not say


class JobStatus(StrEnum):
    """The stage a job is in. Each pipeline stage reads one status and writes the next."""

    NEW = "new"  # just discovered, not yet checked
    FILTERED_OUT = "filtered_out"  # failed a hard rule; the reason is stored
    SCREENED = "screened"  # passed hard rules, waiting for matching
    LOW_MATCH = "low_match"  # scored too low to apply
    MATCHED = "matched"  # good enough to draft an email for
    DRAFTED = "drafted"  # email written, waiting for review
    APPROVED = "approved"  # you (or auto-approve) said yes
    SENDING = "sending"  # set before the SMTP call; never retried automatically
    APPLIED = "applied"  # email sent
    SKIPPED = "skipped"  # you chose not to apply
    FAILED = "failed"  # something went wrong; see status_reason


class SearchCriteria(BaseModel):
    """What to search for: keywords plus the filters chosen in the run wizard."""

    keywords: list[str] = Field(min_length=1)
    country: str | None = None  # None means worldwide
    work_type: WorkType = WorkType.ANY
    posted_within_days: int = Field(default=7, ge=1, le=60)  # only jobs this recent
    results_per_keyword: int = Field(default=50, ge=1, le=500)
    city: str = ""  # optional; combined with the country when searching
    my_experience_years: int | None = Field(default=None, ge=0, le=60)
    min_salary_monthly: int | None = Field(default=None, ge=0)
    salary_currency: str = ""  # the currency of min_salary_monthly
    job_levels: list[JobLevel] = Field(default_factory=list)  # empty = any level
    job_types: list[JobType] = Field(default_factory=list)  # empty = any type

    @field_validator("work_type")
    @classmethod
    def _searchable(cls, value: WorkType) -> WorkType:
        """Reject 'unknown' here: it describes a posting, not a search setting."""
        if value is WorkType.UNKNOWN:
            raise ValueError("work_type must be any, remote, hybrid or onsite")
        return value


class JobPosting(BaseModel):
    """One job as found on a job board, before it is saved to the database."""

    source: str  # where it came from, e.g. "jobspy:indeed"
    title: str
    company: str
    description: str
    location: str | None = None
    url: str | None = None
    emails: list[str] = Field(default_factory=list)  # addresses found in the posting
    date_posted: date | None = None
    work_type: WorkType = WorkType.UNKNOWN


class MatchResult(BaseModel):
    """The exact JSON the LLM must return. Validated before anything trusts it."""

    score: int = Field(ge=0, le=100)  # how well the CV fits the job, 0 to 100
    decision: Literal["apply", "skip"]
    matched_skills: list[str] = Field(default_factory=list, max_length=10)
    missing_skills: list[str] = Field(default_factory=list, max_length=10)
    reason: str = Field(max_length=300)  # short explanation for the decision


class EmailDraft(BaseModel):
    """A ready-to-send application email."""

    to: str  # the company's apply address
    subject: str
    body: str
    attachment: Path  # the CV PDF to attach


class CandidateProfile(BaseModel):
    """Candidate metadata and CV variants loaded from `profiles/<name>/profile.yaml`."""

    name: str
    email: str = ""  # used on portal forms; falls back to the SMTP user
    phone: str = ""
    linkedin: str = ""
    signature: str = ""  # appended to every email
    salary_policy: str = "open_to_discussion"  # never write a salary figure
    resumes: dict[str, Path] = Field(default_factory=dict)  # CV variant name -> PDF path


class JobRecord(BaseModel):
    """Typed database record returned by the repository; hides SQLAlchemy internals."""

    id: int
    dedupe_key: str  # unique key so the same job is never saved twice
    posting: JobPosting
    status: JobStatus
    status_reason: str | None = None  # why it got this status (e.g. the filter that rejected it)
    cv_variant: str | None = None  # which CV the matcher picked
    embed_score: float | None = None  # first-pass similarity score
    match_score: int | None = None  # LLM score, 0 to 100
    matched_skills: list[str] = Field(default_factory=list)
    missing_skills: list[str] = Field(default_factory=list)
    match_reason: str | None = None
    draft: EmailDraft | None = None
    my_status: str | None = None  # your own status, edited in the Excel file
    notes: str | None = None  # your own notes, edited in the Excel file
    created_at: datetime
    updated_at: datetime
    applied_at: datetime | None = None
