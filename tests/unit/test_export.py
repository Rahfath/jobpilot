"""Unit tests for Excel export, edit round-trip, and locked-file fallback."""

from __future__ import annotations

from pathlib import Path

import pytest
from openpyxl import load_workbook
from typer.testing import CliRunner

from jobpilot.cli.app import app
from jobpilot.core.models import EmailDraft, JobPosting, JobStatus, MatchResult
from jobpilot.export.excel import COLUMNS, export_applications
from jobpilot.infra.db import create_session_factory
from jobpilot.infra.repository import JobRepository

runner = CliRunner()


def test_export_creates_sheets_and_preserves_user_edits(tmp_path: Path) -> None:
    db_path = tmp_path / "jobpilot.db"
    xlsx_path = tmp_path / "applications.xlsx"
    repo = JobRepository(create_session_factory(f"sqlite:///{db_path}"))

    pdf = tmp_path / "cv.pdf"
    pdf.write_bytes(b"%PDF-1.4")

    repo.add_new(
        [
            JobPosting(
                source="jobspy:indeed",
                title="Python Dev",
                company="Applied Co",
                description="desc",
                url="https://example.com/1",
                emails=["hr@applied.example"],
            ),
            JobPosting(
                source="jobspy:google",
                title="Backend Eng",
                company="Matched Co",
                description="desc",
                url="https://example.com/2",
                emails=["hr@matched.example"],
            ),
            JobPosting(
                source="jobspy:bayt",
                title="Chef",
                company="Rejected Co",
                description="desc",
            ),
        ]
    )
    jobs = repo.list_by_status(JobStatus.NEW)
    applied_job, matched_job, rejected_job = jobs[0], jobs[1], jobs[2]

    repo.save_draft(
        applied_job.id,
        EmailDraft(
            to="hr@applied.example",
            subject="App",
            body="Body",
            attachment=pdf,
        ),
        status=JobStatus.APPROVED,
    )
    repo.mark_applied(applied_job.id)
    repo.save_match_result(
        matched_job.id,
        status=JobStatus.MATCHED,
        cv_variant="it",
        embed_score=0.8,
        match_result=MatchResult(
            score=85,
            decision="apply",
            missing_skills=["Docker"],
            reason="Good fit",
        ),
    )
    repo.set_status(rejected_job.id, JobStatus.FILTERED_OUT, reason="no apply email")

    first = export_applications(repo, xlsx_path)
    assert first.fallback_used is False
    assert first.sheet_counts == {"Applied": 1, "Matched": 1, "Rejected": 1}

    wb = load_workbook(xlsx_path)
    assert wb.sheetnames == ["Applied", "Matched", "Rejected"]
    ws_applied = wb["Applied"]
    assert ws_applied.freeze_panes == "A2"
    assert [cell.value for cell in ws_applied[1]] == list(COLUMNS)
    link_col = COLUMNS.index("Job link") + 1
    assert ws_applied.cell(row=2, column=link_col).hyperlink is not None

    # User edits My status and Notes in Excel
    my_status_col = COLUMNS.index("My status") + 1
    notes_col = COLUMNS.index("Notes") + 1
    ws_applied.cell(row=2, column=my_status_col).value = "Interview"
    ws_applied.cell(row=2, column=notes_col).value = "Call on Tuesday"
    wb.save(xlsx_path)
    wb.close()

    # Rebuild: edits survive
    second = export_applications(repo, xlsx_path)
    assert second.synced_edits == 1
    wb2 = load_workbook(xlsx_path)
    ws2 = wb2["Applied"]
    assert ws2.cell(row=2, column=my_status_col).value == "Interview"
    assert ws2.cell(row=2, column=notes_col).value == "Call on Tuesday"
    wb2.close()


def test_export_falls_back_when_file_locked(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = tmp_path / "jobpilot.db"
    xlsx_path = tmp_path / "applications.xlsx"
    repo = JobRepository(create_session_factory(f"sqlite:///{db_path}"))

    orig_save = __import__("openpyxl").Workbook.save

    def flaky_save(self: object, filename: Path) -> None:
        if Path(filename) == xlsx_path:
            raise PermissionError("file is open in Excel")
        orig_save(self, filename)

    monkeypatch.setattr("openpyxl.Workbook.save", flaky_save)

    res = export_applications(repo, xlsx_path)
    assert res.fallback_used is True
    assert res.path != xlsx_path
    assert res.path.is_file()


def test_export_cli_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert runner.invoke(app, ["init"]).exit_code == 0
    res = runner.invoke(app, ["export"])
    assert res.exit_code == 0, res.output
    assert (tmp_path / "data" / "applications.xlsx").is_file()
