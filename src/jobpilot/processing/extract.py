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


# "3 years of experience", "2-4 yrs experience", "5+ years' relevant experience".
_EXPERIENCE = re.compile(
    r"(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*)?(?:years?|yrs?)\b[^.\n]{0,50}?\bexperience",
    re.IGNORECASE,
)
_MAX_PLAUSIBLE_YEARS = 15  # larger numbers are usually company history ("25 years in business")

# The line jobpilot adds when a job board gives a salary:
# "Salary (monthly): 80000-120000 LKR" (the range part is optional).
_SALARY = re.compile(r"Salary \(monthly\): (\d+)(?:-(\d+))? ([A-Za-z]{3})")


# Seniority is read from the job title only: descriptions mention "senior" for other reasons.
_LEVEL_PATTERNS = (
    ("intern", re.compile(r"\b(intern|internship|trainee|apprentice)\b", re.IGNORECASE)),
    (
        "senior",
        re.compile(
            r"\b(senior|sr|principal|head of|team lead|tech lead|manager|director|chief)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "junior",
        re.compile(r"\b(junior|jr|entry[- ]level|graduate|fresher|associate)\b", re.IGNORECASE),
    ),
    ("mid", re.compile(r"\b(mid[- ]?level|intermediate)\b", re.IGNORECASE)),
)

# Employment type, read from the title and description. "contract" alone is too common in
# boilerplate, so the description needs a stricter phrase than the title does.
_TYPE_PATTERNS = (
    ("internship", re.compile(r"\b(internship|trainee)\b", re.IGNORECASE)),
    ("part_time", re.compile(r"\bpart[- ]time\b", re.IGNORECASE)),
    (
        "contract",
        re.compile(
            r"\b(contract[- ](?:position|role|basis|job|based)|contractual|freelance"
            r"|fixed[- ]term|temporary)\b",
            re.IGNORECASE,
        ),
    ),
    ("full_time", re.compile(r"\b(full[- ]time|permanent)\b", re.IGNORECASE)),
)
_CONTRACT_IN_TITLE = re.compile(r"\bcontract\b", re.IGNORECASE)


def detect_job_level(title: str, description: str = "") -> str | None:
    """intern, junior, mid or senior from the job title; None when the title does not say."""
    for level, pattern in _LEVEL_PATTERNS:
        if pattern.search(title):
            return level
    # "Entry level" is common in the description and is safe to trust there.
    if re.search(r"\bentry[- ]level\b", description, re.IGNORECASE):
        return "junior"
    return None


def detect_job_type(title: str, description: str = "") -> str | None:
    """full_time, part_time, contract or internship, or None when the posting does not say."""
    text = f"{title}\n{description}"
    for kind, pattern in _TYPE_PATTERNS:
        if pattern.search(text):
            return kind
    return "contract" if _CONTRACT_IN_TITLE.search(title) else None


def required_experience_years(text: str) -> int | None:
    """Smallest number of years of experience the posting asks for, or None if it names none."""
    years = [
        int(match.group(1))
        for match in _EXPERIENCE.finditer(text)
        if int(match.group(1)) <= _MAX_PLAUSIBLE_YEARS
    ]
    return min(years) if years else None


def monthly_salary(text: str) -> tuple[int, int, str] | None:
    """(lowest, highest, CURRENCY) from our "Salary (monthly)" line, or None if not stated."""
    match = _SALARY.search(text)
    if match is None:
        return None
    low = int(match.group(1))
    high = int(match.group(2)) if match.group(2) else low
    return low, max(low, high), match.group(3).upper()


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
