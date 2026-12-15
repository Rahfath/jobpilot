"""Shared pipeline cycle execution used by CLI `run`, `watch`, and the UI worker."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from jobpilot.core.models import EmailDraft, JobRecord, SearchCriteria
from jobpilot.pipeline.runner import DraftReport, MatchReport, Pipeline, ScreenReport


@dataclass(frozen=True)
class CycleResult:
    """Everything one pass through discover -> draft produced, for summaries."""

    added: int
    screen: ScreenReport
    match: MatchReport
    draft: DraftReport


def run_cycle_stages(
    pipeline: Pipeline,
    criteria: SearchCriteria,
    profile_name: str,
    min_llm_score: int,
    *,
    respect_intervals: bool = False,
    on_stage: Callable[[str], None] | None = None,
    on_match: Callable[[JobRecord], None] | None = None,
    on_draft: Callable[[JobRecord, EmailDraft, bool], None] | None = None,
) -> CycleResult:
    """Run discover -> screen -> match -> draft once. Shared by `run`, `watch`, and UI worker.

    on_stage is told the name of each stage before it starts.
    on_match and on_draft are called the moment each job is matched or drafted.
    """
    notify = on_stage or (lambda _text: None)
    notify("Discovering jobs...")
    added = pipeline.discover(
        criteria, respect_intervals=respect_intervals, profile_name=profile_name
    )
    notify("Filtering postings...")
    screen_report = pipeline.screen(criteria, profile_name=profile_name)
    notify("Matching against CVs...")
    match_report = pipeline.match(
        profile_name=profile_name, min_llm_score=min_llm_score, on_match=on_match
    )
    notify("Drafting application emails...")
    draft_report = pipeline.draft(profile_name=profile_name, on_draft=on_draft)
    return CycleResult(
        added=added,
        screen=screen_report,
        match=match_report,
        draft=draft_report,
    )
