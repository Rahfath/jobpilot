"""Hard rules that run before any AI call, cheapest first, so most jobs exit early.

Each rule takes a job and returns either a reason to reject it, or None to keep it.
Rejected jobs are saved with status `filtered_out` and the reason, so nothing disappears silently.
"""

from __future__ import annotations

from collections.abc import Callable

from jobpilot.core.config import FilterSettings
from jobpilot.core.models import JobPosting, SearchCriteria, WorkType
from jobpilot.core.portals import detect_portal

# A rule returns a rejection reason, or None to keep the job.
Rule = Callable[[JobPosting], str | None]


def build_rules(
    cfg: FilterSettings,
    criteria: SearchCriteria,
    recently_applied: set[str],
) -> list[Rule]:
    """Build ordered hard-filter rules (cheapest first).

    `recently_applied` holds company names you already applied to recently,
    so the tool does not send a second application to the same company.
    """
    blacklist = {name.casefold() for name in cfg.company_blacklist}
    excluded_words = [word.casefold() for word in cfg.exclude_title_words]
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

    def work_type_matches(job: JobPosting) -> str | None:
        """Keep jobs whose work type matches your search. Unknown types use the config default."""
        if criteria.work_type == WorkType.ANY:
            return None
        actual = (
            cfg.treat_unknown_work_type_as if job.work_type == WorkType.UNKNOWN else job.work_type
        )
        return None if actual == criteria.work_type else f"work type is {actual}"

    return [has_apply_email, company_allowed, title_allowed, work_type_matches]


def first_rejection(job: JobPosting, rules: list[Rule]) -> str | None:
    """Return the reason from the first rule that rejects the job, or None if all pass.

    Stops at the first failing rule, so later rules never run for that job.
    """
    return next((reason for rule in rules if (reason := rule(job)) is not None), None)
