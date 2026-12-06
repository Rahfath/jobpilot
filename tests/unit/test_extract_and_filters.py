"""Unit tests for email/work-type extraction and hard filter rules (20+ postings)."""

from __future__ import annotations

import pytest

from jobpilot.core.config import FilterSettings
from jobpilot.core.models import JobPosting, SearchCriteria, WorkType
from jobpilot.processing.extract import detect_work_type, enrich, find_emails
from jobpilot.processing.filters import build_rules, first_rejection


def test_find_emails_filters_noreply_and_dedupes() -> None:
    text = (
        "Do not send to NoReply@acme.com, no-reply@acme.com, "
        "donotreply@acme.com, privacy@acme.com, or unsubscribe@acme.com. "
        "Send CVs to HR@Acme.com, jobs@acme.com, and hr@acme.com."
    )
    assert find_emails(text) == ["hr@acme.com", "jobs@acme.com"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Hybrid, 2 days remote per week", WorkType.HYBRID),
        ("100% Remote position", WorkType.REMOTE),
        ("Work from home (WFH) available", WorkType.REMOTE),
        ("Full-time on-site in Doha", WorkType.ONSITE),
        ("In-office engineering role", WorkType.ONSITE),
        ("Office-based team", WorkType.ONSITE),
        ("Competitive salary and benefits", WorkType.UNKNOWN),
    ],
)
def test_detect_work_type_precedence(text: str, expected: WorkType) -> None:
    assert detect_work_type(text) is expected


def test_filters_on_22_postings_cover_every_rejection_reason() -> None:
    cfg = FilterSettings(
        company_blacklist=["Evil Corp", "Spam Ltd"],
        exclude_title_words=["intern", "driver", "nurse"],
        treat_unknown_work_type_as=WorkType.ONSITE,
        skip_company_applied_within_days=30,
    )
    criteria = SearchCriteria(keywords=["developer"], work_type=WorkType.REMOTE)
    recent = {"recent co"}
    rules = build_rules(cfg, criteria, recent)

    cases: list[tuple[JobPosting, str | None]] = [
        # 1-5: no apply email (including noreply-only descriptions)
        (
            JobPosting(source="s", title="Dev 1", company="A", description="Apply on portal"),
            "no apply email",
        ),
        (
            JobPosting(source="s", title="Dev 2", company="B", description="noreply@b.com"),
            "no apply email",
        ),
        (
            JobPosting(source="s", title="Dev 3", company="Evil Corp", description="No email"),
            "no apply email",
        ),
        (
            JobPosting(source="s", title="Intern 4", company="C", description="No email"),
            "no apply email",
        ),
        (
            JobPosting(source="s", title="Dev 5", company="D", description="privacy@d.com"),
            "no apply email",
        ),
        # 6-8: blacklisted companies
        (
            JobPosting(
                source="s", title="Dev 6", company="Evil Corp", description="Remote hr@evil.com"
            ),
            "company is blacklisted",
        ),
        (
            JobPosting(
                source="s", title="Dev 7", company="evil corp", description="Remote hr@evil.com"
            ),
            "company is blacklisted",
        ),
        (
            JobPosting(
                source="s", title="Dev 8", company="Spam Ltd", description="Remote hr@spam.com"
            ),
            "company is blacklisted",
        ),
        # 9-10: recently applied companies
        (
            JobPosting(
                source="s", title="Dev 9", company="Recent Co", description="Remote hr@recent.com"
            ),
            "applied to Recent Co in the last 30 days",
        ),
        (
            JobPosting(
                source="s",
                title="Dev 10",
                company="RECENT CO",
                description="Remote jobs@recent.com",
            ),
            "applied to RECENT CO in the last 30 days",
        ),
        # 11-14: excluded title words
        (
            JobPosting(
                source="s", title="Software Intern", company="Good1", description="Remote hr@g1.com"
            ),
            "title contains 'intern'",
        ),
        (
            JobPosting(
                source="s", title="Delivery Driver", company="Good2", description="Remote hr@g2.com"
            ),
            "title contains 'driver'",
        ),
        (
            JobPosting(
                source="s", title="Staff Nurse", company="Good3", description="Remote hr@g3.com"
            ),
            "title contains 'nurse'",
        ),
        (
            JobPosting(
                source="s", title="QA Internship", company="Good4", description="Remote hr@g4.com"
            ),
            "title contains 'intern'",
        ),
        # 15-18: work type mismatch (including unknown treated as onsite)
        (
            JobPosting(source="s", title="Dev 15", company="G5", description="On-site hr@g5.com"),
            "work type is onsite",
        ),
        (
            JobPosting(
                source="s", title="Dev 16", company="G6", description="Hybrid role hr@g6.com"
            ),
            "work type is hybrid",
        ),
        (
            JobPosting(
                source="s", title="Dev 17", company="G7", description="Great team hr@g7.com"
            ),
            "work type is onsite",
        ),
        (
            JobPosting(source="s", title="Dev 18", company="G8", description="In-office hr@g8.com"),
            "work type is onsite",
        ),
        # 19-22: valid remote postings with apply emails
        (
            JobPosting(
                source="s", title="Backend Dev", company="G9", description="Remote hr@g9.com"
            ),
            None,
        ),
        (
            JobPosting(
                source="s", title="Fullstack Dev", company="G10", description="WFH jobs@g10.com"
            ),
            None,
        ),
        (
            JobPosting(
                source="s",
                title="Python Eng",
                company="G11",
                description="Work from home cv@g11.com",
            ),
            None,
        ),
        (
            JobPosting(
                source="s",
                title="API Dev",
                company="G12",
                description="Remote team careers@g12.com",
            ),
            None,
        ),
    ]

    assert len(cases) == 22
    for posting, expected_reason in cases:
        enriched = enrich(posting)
        assert first_rejection(enriched, rules) == expected_reason
