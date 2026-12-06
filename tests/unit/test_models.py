"""Unit tests for core domain models."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from jobpilot.core.models import JobStatus, MatchResult, SearchCriteria, WorkType


def test_search_criteria_rejects_unknown_work_type() -> None:
    with pytest.raises(ValidationError, match="work_type must be any, remote, hybrid or onsite"):
        SearchCriteria(keywords=["python"], work_type=WorkType.UNKNOWN)


def test_search_criteria_defaults() -> None:
    criteria = SearchCriteria(keywords=["backend"])
    assert criteria.work_type is WorkType.ANY
    assert criteria.posted_within_days == 7
    assert criteria.results_per_keyword == 50


def test_match_result_bounds() -> None:
    result = MatchResult(
        score=85,
        decision="apply",
        matched_skills=["Python"],
        missing_skills=[],
        reason="Strong backend match.",
    )
    assert result.score == 85
    with pytest.raises(ValidationError):
        MatchResult(score=101, decision="apply", reason="Too high")


def test_job_status_values() -> None:
    assert JobStatus.NEW == "new"
    assert JobStatus.SENDING == "sending"
    assert JobStatus.APPLIED == "applied"
