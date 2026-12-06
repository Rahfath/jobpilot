"""Interactive questionary wizard for `jobpilot run` and last-run persistence."""

from __future__ import annotations

from pathlib import Path

import questionary
import typer
from pydantic import BaseModel, Field

from jobpilot.core.config import Settings
from jobpilot.core.models import SearchCriteria, WorkType


class RunAnswers(BaseModel):
    """Saved answers from the interactive `jobpilot run` wizard."""

    keywords: list[str] = Field(min_length=1)
    country: str | None = None
    work_type: WorkType = WorkType.ANY
    posted_within_days: int = Field(default=7, ge=1, le=60)
    min_llm_score: int = Field(default=70, ge=0, le=100)

    def to_criteria(self, results_per_keyword: int) -> SearchCriteria:
        return SearchCriteria(
            keywords=self.keywords,
            country=self.country,
            work_type=self.work_type,
            posted_within_days=self.posted_within_days,
            results_per_keyword=results_per_keyword,
        )


def default_answers(settings: Settings) -> RunAnswers:
    return RunAnswers(
        keywords=list(settings.search.keywords),
        country=settings.search.country,
        work_type=settings.search.work_type,
        posted_within_days=settings.search.posted_within_days,
        min_llm_score=settings.matching.min_llm_score,
    )


def load_last_run(path: Path = Path("data/last_run.json")) -> RunAnswers | None:
    if not path.is_file():
        return None
    try:
        return RunAnswers.model_validate_json(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_last_run(answers: RunAnswers, path: Path = Path("data/last_run.json")) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(answers.model_dump_json(indent=2), encoding="utf-8")


def _ask(prompt: questionary.Question) -> str:
    answer = prompt.ask()
    if answer is None:
        raise typer.Abort()
    return str(answer)


def prompt_run_answers(defaults: RunAnswers) -> RunAnswers:
    """Ask country, work type, keywords, days, and minimum score via questionary."""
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

    return RunAnswers(
        keywords=keywords,
        country=country,
        work_type=WorkType(raw_work),
        posted_within_days=int(raw_days),
        min_llm_score=int(raw_score),
    )
