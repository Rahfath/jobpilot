"""Unit tests for text normalization and dedupe key generation."""

from __future__ import annotations

from jobpilot.core.models import JobPosting
from jobpilot.processing.normalize import build_dedupe_key, clean_whitespace, normalize_posting


def test_clean_whitespace() -> None:
    assert clean_whitespace("  Senior   Python\n\tDeveloper  ") == "Senior Python Developer"


def test_normalize_posting_cleans_fields() -> None:
    posting = JobPosting(
        source="jobspy:indeed",
        title="  Web   Developer ",
        company=" Acme\tCorp ",
        location="  Doha,   Qatar ",
        description="  Hello world  ",
        url=" https://example.com/job/1 ",
        emails=[" Jobs@Acme.com ", "jobs@acme.com"],
    )
    cleaned = normalize_posting(posting)
    assert cleaned.title == "Web Developer"
    assert cleaned.company == "Acme Corp"
    assert cleaned.location == "Doha, Qatar"
    assert cleaned.description == "Hello world"
    assert cleaned.url == "https://example.com/job/1"
    assert cleaned.emails == ["jobs@acme.com"]


def test_dedupe_key_is_case_and_whitespace_insensitive() -> None:
    p1 = JobPosting(
        source="jobspy:indeed",
        title="Web Developer",
        company="Acme Corp",
        description="desc",
        emails=["HR@Acme.com"],
        url="https://indeed.com/1",
    )
    p2 = JobPosting(
        source="jobspy:google",
        title="  web   developer ",
        company="acme  corp",
        description="different desc",
        emails=["hr@acme.com"],
        url="https://google.com/2",
    )
    assert build_dedupe_key(p1) == build_dedupe_key(p2)
