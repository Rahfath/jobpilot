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


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("We need 3 years of experience in Python", 3),
        ("Minimum 2-4 yrs relevant experience", 2),
        ("5+ years of experience with Django. Also 2 years of experience with AWS.", 2),
        ("Over 25 years of experience in the industry", None),  # company history, not a requirement
        ("Fresh graduates welcome", None),
    ],
)
def test_required_experience_years(text: str, expected: int | None) -> None:
    from jobpilot.processing.extract import required_experience_years

    assert required_experience_years(text) == expected


def test_monthly_salary_reads_our_salary_line() -> None:
    from jobpilot.processing.extract import monthly_salary

    assert monthly_salary("Great job.\n\nSalary (monthly): 80000-120000 lkr") == (
        80000,
        120000,
        "LKR",
    )
    assert monthly_salary("Salary (monthly): 90000 USD") == (90000, 90000, "USD")
    assert monthly_salary("Competitive salary") is None


def _job(title: str = "Developer", description: str = "Send CV to hr@acme.com") -> JobPosting:
    return JobPosting(
        source="test",
        title=title,
        company="Acme",
        description=description,
        emails=["hr@acme.com"],
    )


def test_experience_filter_rejects_only_clearly_senior_jobs() -> None:
    criteria = SearchCriteria(keywords=["dev"], my_experience_years=2)
    rules = build_rules(FilterSettings(), criteria, set())  # tolerance is 1 year

    assert first_rejection(_job(description="hr@acme.com 3 years of experience"), rules) is None
    reason = first_rejection(_job(description="hr@acme.com 5 years of experience"), rules)
    assert reason == "asks for 5 years of experience (you have 2)"
    assert first_rejection(_job(description="hr@acme.com no level stated"), rules) is None

    # Not set: the rule does nothing.
    open_rules = build_rules(FilterSettings(), SearchCriteria(keywords=["dev"]), set())
    assert (
        first_rejection(_job(description="hr@acme.com 9 years of experience"), open_rules) is None
    )


def test_salary_filter_compares_only_same_currency_and_stated_pay() -> None:
    criteria = SearchCriteria(keywords=["dev"], min_salary_monthly=100000, salary_currency="lkr")
    rules = build_rules(FilterSettings(), criteria, set())

    low = _job(description="hr@acme.com\n\nSalary (monthly): 60000-80000 LKR")
    assert first_rejection(low, rules) == "pays up to 80000 LKR/month (your minimum is 100000)"
    ok = _job(description="hr@acme.com\n\nSalary (monthly): 90000-150000 LKR")
    assert first_rejection(ok, rules) is None
    other_currency = _job(description="hr@acme.com\n\nSalary (monthly): 500 USD")
    assert first_rejection(other_currency, rules) is None  # cannot compare, so keep it
    assert first_rejection(_job(), rules) is None  # no pay stated, so keep it

    # Without a currency the rule is off, even when a minimum is set.
    no_currency = SearchCriteria(keywords=["dev"], min_salary_monthly=100000)
    assert first_rejection(low, build_rules(FilterSettings(), no_currency, set())) is None


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Software Engineering Intern", "intern"),
        ("Senior Python Developer", "senior"),
        ("Engineering Manager", "senior"),
        ("Junior QA Engineer", "junior"),
        ("Associate Software Engineer", "junior"),
        ("Mid-level Designer", "mid"),
        ("Lead Generation Specialist", None),  # "lead" alone is not a seniority
        ("Web Developer", None),
    ],
)
def test_detect_job_level_reads_the_title(title: str, expected: str | None) -> None:
    from jobpilot.processing.extract import detect_job_level

    assert detect_job_level(title) == expected
    assert detect_job_level("Developer", "This is an entry level role") == "junior"


@pytest.mark.parametrize(
    ("title", "description", "expected"),
    [
        ("Developer", "Full-time position in Colombo", "full_time"),
        ("Developer (Part Time)", "", "part_time"),
        ("Designer", "This is a contract position for 6 months", "contract"),
        ("Contract Developer", "", "contract"),
        ("Developer", "Sign an employment contract after the offer", None),  # boilerplate
        ("Marketing Internship", "", "internship"),
        ("Developer", "No details", None),
    ],
)
def test_detect_job_type(title: str, description: str, expected: str | None) -> None:
    from jobpilot.processing.extract import detect_job_type

    assert detect_job_type(title, description) == expected


def test_level_and_type_filters_keep_unknowns_and_reject_other_choices() -> None:
    criteria = SearchCriteria(
        keywords=["dev"], job_levels=["junior", "mid"], job_types=["full_time"]
    )
    rules = build_rules(FilterSettings(), criteria, set())

    assert first_rejection(_job(title="Junior Developer"), rules) is None
    assert first_rejection(_job(title="Web Developer"), rules) is None  # level not stated
    assert first_rejection(_job(title="Senior Developer"), rules) == "level is senior"
    part = _job(description="hr@acme.com part-time role")
    assert first_rejection(part, rules) == "job type is part_time"


def test_asking_for_interns_overrides_the_default_intern_exclusion() -> None:
    cfg = FilterSettings()  # excludes the word "intern" by default
    intern = _job(title="Software Engineering Intern")
    default_rules = build_rules(cfg, SearchCriteria(keywords=["dev"]), set())
    assert first_rejection(intern, default_rules) == "title contains 'intern'"

    wanted = SearchCriteria(keywords=["dev"], job_levels=["intern"])
    assert first_rejection(intern, build_rules(cfg, wanted, set())) is None


def test_must_mention_words_need_at_least_one_match() -> None:
    cfg = FilterSettings(must_mention_words=["Python", "React"])
    rules = build_rules(cfg, SearchCriteria(keywords=["dev"]), set())

    assert first_rejection(_job(description="hr@acme.com We use python daily"), rules) is None
    assert (
        first_rejection(_job(description="hr@acme.com We use Java"), rules)
        == "does not mention any of: Python, React"
    )
    assert (
        first_rejection(
            _job(), build_rules(FilterSettings(), SearchCriteria(keywords=["d"]), set())
        )
        is None
    )
