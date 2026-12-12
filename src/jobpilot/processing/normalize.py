"""Text normalization and deterministic deduplication keys.

Normalizing first means "ACME  Ltd " and "acme ltd" are treated as the same company.
"""

from __future__ import annotations

import hashlib

from jobpilot.core.models import JobPosting


def clean_whitespace(text: str) -> str:
    """Collapse runs of whitespace (spaces, tabs, new lines) into single spaces."""
    return " ".join(text.split())


def normalize_posting(posting: JobPosting) -> JobPosting:
    """Return a copy of the posting with cleaned whitespace and normalized emails."""
    emails = list(dict.fromkeys(e.strip().lower() for e in posting.emails if e.strip()))
    location = clean_whitespace(posting.location) if posting.location else None
    return posting.model_copy(
        update={
            "title": clean_whitespace(posting.title) or "Untitled",
            "company": clean_whitespace(posting.company) or "Unknown company",
            "location": location or None,
            "description": posting.description.strip(),
            "url": posting.url.strip() if posting.url else None,
            "emails": emails,
        }
    )


def build_dedupe_key(posting: JobPosting) -> str:
    """Build a stable SHA-256 key from company + title + primary email or URL.

    The same job seen on two runs gives the same key, so it is stored only once.
    """
    contact = (
        posting.emails[0].strip().casefold()
        if posting.emails
        else (posting.url or "").strip().casefold()
    )
    raw = (
        f"{clean_whitespace(posting.company).casefold()}|"
        f"{clean_whitespace(posting.title).casefold()}|"
        f"{contact}"
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
