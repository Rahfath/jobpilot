"""Hard rules that run before any AI call, cheapest first, so most jobs exit early.

Each rule takes a job and returns either a reason to reject it, or None to keep it.
Rejected jobs are saved with status `filtered_out` and the reason, so nothing disappears silently.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from functools import lru_cache

from jobpilot.core.config import FilterSettings
from jobpilot.core.models import JobPosting, SearchCriteria, WorkType
from jobpilot.core.portals import detect_portal
from jobpilot.processing.extract import (
    detect_job_level,
    detect_job_type,
    monthly_salary,
    required_experience_years,
)

# A rule returns a rejection reason, or None to keep the job.
Rule = Callable[[JobPosting], str | None]

# Words that say little about the field ("engineer" fits civil, electrical and software work),
# so they do not count when deciding whether a job title relates to your keywords.
_GENERIC_WORDS = frozenset(
    {
        "and",
        "the",
        "for",
        "with",
        "of",
        "full",
        "part",
        "time",
        "job",
        "jobs",
        "remote",
        "engineer",
        "engineering",
        "executive",
        "manager",
        "assistant",
        "officer",
        "senior",
        "junior",
        "lead",
        "intern",
        "trainee",
        "specialist",
        "associate",
        "analyst",
        "consultant",
        "coordinator",
        "administrator",
    }  # fmt: skip
)
_WORD = re.compile(r"[a-z0-9][a-z0-9+#.]*")


@dataclass(frozen=True)
class Relevance:
    """What counts as "related to you": title words from your keywords, and your CV skills."""

    title_words: frozenset[str]
    skills: tuple[str, ...]


@lru_cache(maxsize=512)
def _term_pattern(term: str) -> re.Pattern[str]:
    """Whole-word, case-insensitive pattern; works for terms like "node.js" and "c++"."""
    return re.compile(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", re.IGNORECASE)


def has_term(text: str, term: str) -> bool:
    """True if `term` appears in `text` as a whole word or phrase."""
    return bool(term.strip()) and _term_pattern(term.strip()).search(text) is not None


def skill_hits(text: str, skills: Iterable[str]) -> int:
    """How many of your CV skills the text mentions."""
    return sum(1 for skill in skills if has_term(text, skill))


def distinctive_words(keywords: Iterable[str]) -> frozenset[str]:
    """The telling words of your keywords: "node.js developer" gives node.js and developer."""
    words: set[str] = set()
    for keyword in keywords:
        for token in _WORD.findall(keyword.casefold()):
            word = token.rstrip(".")
            if len(word) >= 2 and word not in _GENERIC_WORDS:
                words.add(word)
    return frozenset(words)


def build_relevance(keywords: Iterable[str], skills: Iterable[str]) -> Relevance | None:
    """None when there is nothing to compare against (the rule then does nothing)."""
    title_words = distinctive_words(keywords)
    skill_list = tuple(dict.fromkeys(s.strip() for s in skills if s.strip()))
    if not title_words and not skill_list:
        return None
    return Relevance(title_words=title_words, skills=skill_list)


def build_rules(
    cfg: FilterSettings,
    criteria: SearchCriteria,
    recently_applied: set[str],
    relevance: Relevance | None = None,
) -> list[Rule]:
    """Build ordered hard-filter rules (cheapest first).

    `recently_applied` holds company names you already applied to recently,
    so the tool does not send a second application to the same company.
    """
    blacklist = {name.casefold() for name in cfg.company_blacklist}
    excluded_words = [word.casefold() for word in cfg.exclude_title_words]
    if "intern" in criteria.job_levels or "internship" in criteria.job_types:
        # You asked for internships, so an excluded word like 'intern' must not hide them.
        excluded_words = [word for word in excluded_words if word != "intern"]
    must_mention = [word.casefold() for word in cfg.must_mention_words if word.strip()]
    recent_cf = {name.casefold() for name in recently_applied}

    def has_apply_email(job: JobPosting) -> str | None:
        """Keep jobs that have an email to apply to, or a known portal form (if allowed)."""
        if job.emails:
            return None
        if cfg.allow_portal_jobs and detect_portal(job.url):
            return None  # applied through the ATS form by `jobpilot portal`
        return "no apply email"

    def company_allowed(job: JobPosting) -> str | None:
        """Reject blacklisted companies and companies applied to recently."""
        company = job.company.casefold()
        if company in blacklist:
            return "company is blacklisted"
        if company in recent_cf:
            return (
                f"applied to {job.company} in the last {cfg.skip_company_applied_within_days} days"
            )
        return None

    def title_allowed(job: JobPosting) -> str | None:
        """Reject titles containing an excluded word, such as 'intern'."""
        title = job.title.casefold()
        hit = next((word for word in excluded_words if word in title), None)
        return f"title contains '{hit}'" if hit else None

    def related_to_you(job: JobPosting) -> str | None:
        """Keep jobs whose title has a keyword word, or whose text mentions your CV skills."""
        if relevance is None or not cfg.require_relevance:
            return None
        if any(has_term(job.title, word) for word in relevance.title_words):
            return None
        text = f"{job.title}\n{job.description}"
        if relevance.skills and skill_hits(text, relevance.skills) >= cfg.min_skill_hits:
            return None
        return "not related to your keywords or CV skills"

    def work_type_matches(job: JobPosting) -> str | None:
        """Keep jobs whose work type matches your search. Unknown types use the config default."""
        if criteria.work_type == WorkType.ANY:
            return None
        actual = (
            cfg.treat_unknown_work_type_as if job.work_type == WorkType.UNKNOWN else job.work_type
        )
        return None if actual == criteria.work_type else f"work type is {actual}"

    def mentions_required_word(job: JobPosting) -> str | None:
        """Keep only jobs that mention at least one of your must-have words."""
        if not must_mention:
            return None
        text = f"{job.title}\n{job.description}".casefold()
        if any(word in text for word in must_mention):
            return None
        return "does not mention any of: " + ", ".join(cfg.must_mention_words)

    def level_ok(job: JobPosting) -> str | None:
        """Keep jobs at the levels you chose. A job whose title names no level is kept."""
        if not criteria.job_levels:
            return None
        level = detect_job_level(job.title, job.description)
        return None if level is None or level in criteria.job_levels else f"level is {level}"

    def type_ok(job: JobPosting) -> str | None:
        """Keep jobs of the employment types you chose. Unstated types are kept."""
        if not criteria.job_types:
            return None
        kind = detect_job_type(job.title, job.description)
        return None if kind is None or kind in criteria.job_types else f"job type is {kind}"

    def experience_ok(job: JobPosting) -> str | None:
        """Reject jobs that ask for clearly more years of experience than you have."""
        mine = criteria.my_experience_years
        if mine is None:
            return None
        needed = required_experience_years(f"{job.title}\n{job.description}")
        if needed is None or needed <= mine + cfg.experience_tolerance_years:
            return None
        return f"asks for {needed} years of experience (you have {mine})"

    def salary_ok(job: JobPosting) -> str | None:
        """Reject jobs whose stated pay is below your minimum (same currency only)."""
        minimum = criteria.min_salary_monthly
        currency = criteria.salary_currency.strip().upper()
        if not minimum or not currency:
            return None
        salary = monthly_salary(job.description)
        if salary is None or salary[2] != currency or salary[1] >= minimum:
            return None
        return f"pays up to {salary[1]} {currency}/month (your minimum is {minimum})"

    return [
        has_apply_email,
        company_allowed,
        title_allowed,
        related_to_you,
        work_type_matches,
        level_ok,
        type_ok,
        mentions_required_word,
        experience_ok,
        salary_ok,
    ]


def first_rejection(job: JobPosting, rules: list[Rule]) -> str | None:
    """Return the reason from the first rule that rejects the job, or None if all pass.

    Stops at the first failing rule, so later rules never run for that job.
    """
    return next((reason for rule in rules if (reason := rule(job)) is not None), None)
