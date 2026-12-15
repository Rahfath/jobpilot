"""Interactive questionary wizard for `jobpilot run` and last-run persistence."""

from __future__ import annotations

from pathlib import Path

import questionary
import typer
from pydantic import BaseModel, Field

from jobpilot.core.config import Settings
from jobpilot.core.models import JobLevel, JobType, SearchCriteria, WorkType


class RunAnswers(BaseModel):
    """Saved answers from the interactive `jobpilot run` wizard."""

    keywords: list[str] = Field(min_length=1)
    country: str | None = None  # None means worldwide
    work_type: WorkType = WorkType.ANY
    posted_within_days: int = Field(default=7, ge=1, le=60)
    min_llm_score: int = Field(default=70, ge=0, le=100)
    # Optional extras taken from config.yaml; the wizard keeps them as they are.
    city: str = ""
    my_experience_years: int | None = Field(default=None, ge=0, le=60)
    min_salary_monthly: int | None = Field(default=None, ge=0)
    salary_currency: str = ""
    job_levels: list[JobLevel] = Field(default_factory=list)
    job_types: list[JobType] = Field(default_factory=list)

    def to_criteria(self, results_per_keyword: int) -> SearchCriteria:
        """Convert the answers into the SearchCriteria the pipeline uses."""
        return SearchCriteria(
            keywords=self.keywords,
            country=self.country,
            work_type=self.work_type,
            posted_within_days=self.posted_within_days,
            results_per_keyword=results_per_keyword,
            city=self.city,
            my_experience_years=self.my_experience_years,
            min_salary_monthly=self.min_salary_monthly,
            salary_currency=self.salary_currency,
            job_levels=self.job_levels,
            job_types=self.job_types,
        )


def default_answers(settings: Settings) -> RunAnswers:
    """Starting answers taken from config.yaml."""
    return RunAnswers(
        keywords=list(settings.search.keywords),
        country=settings.search.country,
        work_type=settings.search.work_type,
        posted_within_days=settings.search.posted_within_days,
        min_llm_score=settings.matching.min_llm_score,
        city=settings.search.city,
        my_experience_years=settings.search.my_experience_years,
        min_salary_monthly=settings.search.min_salary_monthly,
        salary_currency=settings.search.salary_currency,
        job_levels=list(settings.search.job_levels),
        job_types=list(settings.search.job_types),
    )


def load_last_run(path: Path = Path("data/last_run.json")) -> RunAnswers | None:
    """Read the answers saved by the previous run. Returns None if missing or unreadable."""
    if not path.is_file():
        return None
    try:
        return RunAnswers.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_last_run(answers: RunAnswers, path: Path = Path("data/last_run.json")) -> None:
    """Save the answers as JSON so `jobpilot run --last` can reuse them."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(answers.model_dump_json(indent=2), encoding="utf-8")


def _ask(prompt: questionary.Question) -> str:
    """Show one question. Ctrl+C (no answer) stops the whole command."""
    answer = prompt.ask()
    if answer is None:
        raise typer.Abort()
    return str(answer)


def prompt_run_answers(defaults: RunAnswers) -> RunAnswers:
    """Ask country, work type, keywords, days, and minimum score via questionary.

    Each question has the previous answer (or the config default) pre-filled.
    """
    # Typing "worldwide", "all" or "none" means no country filter.
    raw_country = _ask(
        questionary.text(
            "Country (leave blank or 'worldwide' for anywhere):",
            default=defaults.country or "worldwide",
        )
    ).strip()
    country = None if raw_country.casefold() in {"", "worldwide", "all", "none"} else raw_country

    raw_work = _ask(
        questionary.select(
            "Work type:",
            choices=[
                w.value for w in (WorkType.ANY, WorkType.REMOTE, WorkType.HYBRID, WorkType.ONSITE)
            ],
            default=defaults.work_type.value,
        )
    )

    raw_keywords = _ask(
        questionary.text(
            "Keywords (comma-separated):",
            default=", ".join(defaults.keywords),
        )
    )
    keywords = [k.strip() for k in raw_keywords.split(",") if k.strip()] or defaults.keywords

    raw_days = _ask(
        questionary.text(
            "Posted within how many days (1-60)?",
            default=str(defaults.posted_within_days),
            validate=lambda v: (
                v.isdigit() and 1 <= int(v) <= 60 or "Enter a number between 1 and 60"
            ),
        )
    )

    raw_score = _ask(
        questionary.text(
            "Minimum LLM match score (0-100)?",
            default=str(defaults.min_llm_score),
            validate=lambda v: (
                v.isdigit() and 0 <= int(v) <= 100 or "Enter a number between 0 and 100"
            ),
        )
    )

    return defaults.model_copy(
        update={
            "keywords": keywords,
            "country": country,
            "work_type": WorkType(raw_work),
            "posted_within_days": int(raw_days),
            "min_llm_score": int(raw_score),
        }
    )
