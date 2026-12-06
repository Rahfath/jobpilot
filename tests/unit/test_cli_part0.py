"""CLI tests for Part 0 (`jobpilot init` and `jobpilot doctor`)."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from jobpilot.cli.app import app

runner = CliRunner()


def test_init_creates_expected_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    result = runner.invoke(app, ["init"])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "config.yaml").is_file()
    assert (tmp_path / ".env").is_file()
    assert (tmp_path / "profiles" / "default" / "profile.yaml").is_file()
    assert (tmp_path / "data" / "logs" / "jobpilot.log").is_file()
    assert (tmp_path / "data" / "jobpilot.db").is_file()


def test_doctor_fails_when_unconfigured_and_passes_with_mocked_checks(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    init_res = runner.invoke(app, ["init"])
    assert init_res.exit_code == 0

    # Freshly initialized workspace has empty .env and no CV PDFs yet
    doctor_fail = runner.invoke(app, ["doctor"])
    assert doctor_fail.exit_code == 1
    assert "FAIL" in doctor_fail.output

    # Populate CV PDFs, .env, and mock external network calls
    profile_dir = tmp_path / "profiles" / "default"
    for pdf in ("cv_web.pdf", "cv_marketing.pdf", "cv_it.pdf"):
        (profile_dir / pdf).write_bytes(b"%PDF-1.4\n")
    (tmp_path / ".env").write_text(
        "JOBPILOT_LLM__API_KEY=test-key\n"
        "JOBPILOT_SMTP__USER=me@gmail.com\n"
        "JOBPILOT_SMTP__APP_PASSWORD=test-pass\n",
        encoding="utf-8",
    )

    monkeypatch.setattr(
        "jobpilot.cli.app._check_llm", lambda _s, rec: rec("LLM API", "PASS", "mocked")
    )
    monkeypatch.setattr(
        "jobpilot.cli.app._check_smtp", lambda _s, rec: rec("SMTP login", "PASS", "mocked")
    )

    doctor_pass = runner.invoke(app, ["doctor"])
    assert doctor_pass.exit_code == 0, doctor_pass.output
    assert "FAIL" not in doctor_pass.output
