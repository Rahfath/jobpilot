"""Unit tests for the per-source fetch timer used by `watch`."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

from jobpilot.sources.state import SourceState

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def test_never_fetched_is_due(tmp_path: Path) -> None:
    state = SourceState(tmp_path / "state.json")
    assert state.is_due("wordpress:jobseeker", 30, now=NOW)
    assert state.minutes_until_due("wordpress:jobseeker", 30, now=NOW) == 0


def test_interval_zero_is_always_due(tmp_path: Path) -> None:
    state = SourceState(tmp_path / "state.json")
    state.mark_fetched("html:x", NOW)
    assert state.is_due("html:x", 0, now=NOW)


def test_due_only_after_interval_passes(tmp_path: Path) -> None:
    state = SourceState(tmp_path / "state.json")
    state.mark_fetched("jobspy:linkedin", NOW)

    assert not state.is_due("jobspy:linkedin", 180, now=NOW + timedelta(minutes=179))
    assert state.is_due("jobspy:linkedin", 180, now=NOW + timedelta(minutes=180))
    assert state.minutes_until_due("jobspy:linkedin", 180, now=NOW + timedelta(minutes=170)) == 11


def test_mark_fetched_persists_across_instances(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    SourceState(path).mark_fetched("wordpress:jobseeker", NOW)
    assert SourceState(path).last_fetch("wordpress:jobseeker") == NOW


def test_corrupt_file_is_treated_as_never_fetched(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text("{not json", encoding="utf-8")
    state = SourceState(path)
    assert state.last_fetch("anything") is None
    assert state.is_due("anything", 30, now=NOW)


def test_non_object_file_is_ignored(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text("[1, 2, 3]", encoding="utf-8")
    assert SourceState(path).last_fetch("anything") is None


def test_bad_timestamp_is_treated_as_never_fetched(tmp_path: Path) -> None:
    path = tmp_path / "state.json"
    path.write_text('{"x": "yesterday"}', encoding="utf-8")
    assert SourceState(path).last_fetch("x") is None
