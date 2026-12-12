"""Pulls apply-by-email addresses and the work arrangement out of posting text."""

from __future__ import annotations

import re

from jobpilot.core.models import JobPosting, WorkType

# Pattern for an email address, such as name@company.com.
_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
# Addresses that do not read applications, so they are ignored.
_NOT_FOR_CVS = ("noreply", "no-reply", "donotreply", "privacy", "unsubscribe")

# Order matters: "hybrid, 2 days remote" must read as hybrid, not remote.
_WORK_TYPE_PATTERNS = (
    (WorkType.HYBRID, re.compile(r"\bhybrid\b", re.IGNORECASE)),
    (WorkType.REMOTE, re.compile(r"\b(remote|work from home|wfh)\b", re.IGNORECASE)),
    (WorkType.ONSITE, re.compile(r"\b(on[- ]?site|in[- ]office|office[- ]based)\b", re.IGNORECASE)),
)


def find_emails(text: str) -> list[str]:
    """Unique addresses in order of appearance, minus ones that never take CVs."""
    found = (match.lower() for match in _EMAIL.findall(text))
    # dict.fromkeys removes duplicates while keeping the original order.
    return list(dict.fromkeys(email for email in found if not email.startswith(_NOT_FOR_CVS)))


def detect_work_type(text: str) -> WorkType:
    """Detect work arrangement from posting text; hybrid is checked before remote."""
    return next(
        (kind for kind, pattern in _WORK_TYPE_PATTERNS if pattern.search(text)),
        WorkType.UNKNOWN,  # no keyword found
    )


def enrich(posting: JobPosting) -> JobPosting:
    """Adds the emails found in the description and the detected work type.

    Returns a new posting; the original is not changed.
    """
    emails = list(
        dict.fromkeys([*(e.lower() for e in posting.emails), *find_emails(posting.description)])
    )
    detected = detect_work_type(f"{posting.title}\n{posting.location or ''}\n{posting.description}")
    # Keep the work type we already had unless the text gave a clear answer.
    work_type = detected if detected is not WorkType.UNKNOWN else posting.work_type
    return posting.model_copy(update={"emails": emails, "work_type": work_type})
