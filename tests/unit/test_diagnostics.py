"""Unit tests for shared diagnostics (`core/diagnostics.py`)."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobpilot.core.config import Settings
from jobpilot.core.diagnostics import DiagnosticCheck, run_diagnostics


def test_diagnostics_reports_missing_config(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    results = run_diagnostics()
    assert len(results) == 1
    assert results[0].name == "Config (config.yaml)"
    assert results[0].status == "FAIL"
    assert results[0].fix


def test_diagnostics_passes_when_configured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "logs").mkdir(parents=True)
    profile_dir = tmp_path / "profiles" / "default"
    profile_dir.mkdir(parents=True)
    (profile_dir / "profile.yaml").write_text(
        "name: Jane Doe\nresumes:\n  it: cv_it.pdf\n",
        encoding="utf-8",
    )
    (profile_dir / "cv_it.pdf").write_bytes(b"%PDF-1.4\n")
    (tmp_path / "config.yaml").write_text("database_url: sqlite:///data/jobpilot.db\n")

    results = run_diagnostics(
        llm_checker=lambda _s: DiagnosticCheck(name="LLM API", status="PASS", detail="ok"),
        smtp_checker=lambda _s: DiagnosticCheck(name="SMTP login", status="PASS", detail="ok"),
    )
    assert all(c.status == "PASS" for c in results), results


def test_diagnostics_flags_missing_cv_pdf(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "logs").mkdir(parents=True)
    profile_dir = tmp_path / "profiles" / "default"
    profile_dir.mkdir(parents=True)
    (profile_dir / "profile.yaml").write_text(
        "name: Jane Doe\nresumes:\n  it: missing.pdf\n",
        encoding="utf-8",
    )
    (tmp_path / "config.yaml").write_text("database_url: sqlite:///data/jobpilot.db\n")

    results = run_diagnostics(
        llm_checker=lambda _s: DiagnosticCheck(name="LLM API", status="PASS", detail="ok"),
        smtp_checker=lambda _s: DiagnosticCheck(name="SMTP login", status="PASS", detail="ok"),
    )
    cv_check = next(c for c in results if c.name == "CV files")
    assert cv_check.status == "FAIL"
    assert "missing.pdf" in cv_check.detail


def test_diagnostics_settings_type_smoke(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    s = Settings(_env_file=None, database_url=f"sqlite:///{(tmp_path / 't.db').as_posix()}")
    assert s.sending.dry_run is True
