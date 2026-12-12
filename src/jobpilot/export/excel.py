"""Exports jobs to applications.xlsx and preserves user edits in My status and Notes."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from jobpilot.core.models import JobRecord, JobStatus
from jobpilot.infra.repository import JobRepository

log = logging.getLogger(__name__)

COLUMNS: tuple[str, ...] = (
    "Job ID",
    "Date found",
    "Date applied",
    "Company",
    "Job title",
    "Location",
    "Work type",
    "Source",
    "Match score",
    "Missing skills",
    "CV used",
    "Sent to",
    "Job link",
    "Status",
    "My status",
    "Notes",
)

# Visual style of the spreadsheet: dark blue header, blue underlined links.
_HEADER_FILL = PatternFill(start_color="1F4E78", end_color="1F4E78", fill_type="solid")
_HEADER_FONT = Font(bold=True, color="FFFFFF")
_LINK_FONT = Font(color="0563C1", underline="single")

# Row colour for each status, so you can scan the Status column at a glance.
_STATUS_FILLS: dict[JobStatus, PatternFill] = {
    JobStatus.APPLIED: PatternFill(start_color="D9EAD3", end_color="D9EAD3", fill_type="solid"),
    JobStatus.APPROVED: PatternFill(start_color="CFE2F3", end_color="CFE2F3", fill_type="solid"),
    JobStatus.MATCHED: PatternFill(start_color="D0E0E3", end_color="D0E0E3", fill_type="solid"),
    JobStatus.DRAFTED: PatternFill(start_color="FFF2CC", end_color="FFF2CC", fill_type="solid"),
    JobStatus.SENDING: PatternFill(start_color="FCE5CD", end_color="FCE5CD", fill_type="solid"),
    JobStatus.FAILED: PatternFill(start_color="F4CCCC", end_color="F4CCCC", fill_type="solid"),
    JobStatus.FILTERED_OUT: PatternFill(
        start_color="F4CCCC", end_color="F4CCCC", fill_type="solid"
    ),
    JobStatus.LOW_MATCH: PatternFill(start_color="EFEFEF", end_color="EFEFEF", fill_type="solid"),
    JobStatus.SKIPPED: PatternFill(start_color="EFEFEF", end_color="EFEFEF", fill_type="solid"),
}

# Which statuses go on the "Applied" and "Rejected" sheets. Everything else goes on "Matched".
_APPLIED_STATUSES = {JobStatus.APPLIED, JobStatus.SENDING, JobStatus.FAILED}
_REJECTED_STATUSES = {JobStatus.FILTERED_OUT, JobStatus.LOW_MATCH}


@dataclass(frozen=True)
class ExportResult:
    """What the export did: where the file went and what was in it."""

    path: Path  # where the file was written (may be a timestamped copy)
    fallback_used: bool  # True if the normal file was locked and a copy was written
    sheet_counts: dict[str, int]  # rows per sheet
    synced_edits: int  # how many of your My status / Notes edits were saved back


def _clean_cell_text(value: object) -> str | None:
    """Trim a spreadsheet cell; empty cells become None."""
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def read_user_edits(xlsx_path: Path) -> dict[int, tuple[str | None, str | None]]:
    """Read `My status` and `Notes` keyed by `Job ID` from an existing workbook.

    Looks at every sheet, so edits made on any sheet are picked up.
    """
    if not xlsx_path.is_file():
        return {}

    edits: dict[int, tuple[str | None, str | None]] = {}
    wb = load_workbook(xlsx_path, data_only=True)
    try:
        for ws in wb.worksheets:
            rows = list(ws.iter_rows(values_only=True))
            if not rows:
                continue
            headers = [str(h).strip() if h is not None else "" for h in rows[0]]
            if "Job ID" not in headers:  # skip sheets that are not job tables
                continue
            id_idx = headers.index("Job ID")
            my_idx = headers.index("My status") if "My status" in headers else None
            notes_idx = headers.index("Notes") if "Notes" in headers else None
            if my_idx is None and notes_idx is None:
                continue

            for row in rows[1:]:
                raw_id = row[id_idx] if id_idx < len(row) else None
                if raw_id is None:
                    continue
                try:
                    job_id = int(str(raw_id).strip())
                except ValueError:
                    continue
                my_status = (
                    _clean_cell_text(row[my_idx])
                    if my_idx is not None and my_idx < len(row)
                    else None
                )
                notes = (
                    _clean_cell_text(row[notes_idx])
                    if notes_idx is not None and notes_idx < len(row)
                    else None
                )
                edits[job_id] = (my_status, notes)
    finally:
        wb.close()
    return edits


def _write_sheet(ws: Worksheet, jobs: list[JobRecord]) -> None:
    """Fill one sheet: header row, one row per job, links, colours, widths."""
    ws.append(list(COLUMNS))
    for col_idx in range(1, len(COLUMNS) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = _HEADER_FILL
        cell.font = _HEADER_FONT
        cell.alignment = Alignment(vertical="center")

    link_col = COLUMNS.index("Job link") + 1
    status_col = COLUMNS.index("Status") + 1

    for row_idx, job in enumerate(jobs, start=2):
        sent_to = (
            job.draft.to
            if job.draft is not None
            else (job.posting.emails[0] if job.posting.emails else "")
        )
        ws.append(
            [
                job.id,
                job.created_at.date().isoformat(),
                job.applied_at.date().isoformat() if job.applied_at else "",
                job.posting.company,
                job.posting.title,
                job.posting.location or "",
                job.posting.work_type.value,
                job.posting.source,
                job.match_score if job.match_score is not None else "",
                ", ".join(job.missing_skills),
                job.cv_variant or "",
                sent_to,
                job.posting.url or "",
                job.status.value,
                job.my_status or "",
                job.notes or "",
            ]
        )

        if job.posting.url:
            link_cell = ws.cell(row=row_idx, column=link_col)
            link_cell.hyperlink = job.posting.url
            link_cell.font = _LINK_FONT

        fill = _STATUS_FILLS.get(job.status)
        if fill is not None:
            ws.cell(row=row_idx, column=status_col).fill = fill

    ws.freeze_panes = "A2"  # keep the header row visible while scrolling
    ws.auto_filter.ref = ws.dimensions  # add filter buttons to the header

    for col_idx in range(1, len(COLUMNS) + 1):
        letter = get_column_letter(col_idx)
        max_len = max(
            (len(str(ws.cell(row=r, column=col_idx).value or "")) for r in range(1, len(jobs) + 2)),
            default=10,
        )
        ws.column_dimensions[letter].width = min(max(max_len + 3, 12), 48)


def export_applications(repo: JobRepository, xlsx_path: Path) -> ExportResult:
    """Sync user edits from xlsx_path into SQLite, then rebuild applications.xlsx.

    Order matters: your edits are read first, so the rebuild does not overwrite them.
    """
    synced_edits = 0
    if xlsx_path.is_file():
        try:
            edits = read_user_edits(xlsx_path)
            synced_edits = repo.update_user_notes(edits)
        except Exception:
            log.exception("Failed reading user edits from %s; continuing export", xlsx_path)

    all_jobs = repo.list_all()
    applied = [j for j in all_jobs if j.status in _APPLIED_STATUSES]
    rejected = [j for j in all_jobs if j.status in _REJECTED_STATUSES]
    matched = [
        j
        for j in all_jobs
        if j.status not in _APPLIED_STATUSES and j.status not in _REJECTED_STATUSES
    ]

    wb = Workbook()
    ws_applied = wb.active
    assert ws_applied is not None
    ws_applied.title = "Applied"
    _write_sheet(ws_applied, applied)

    ws_matched = wb.create_sheet("Matched")
    _write_sheet(ws_matched, matched)

    ws_rejected = wb.create_sheet("Rejected")
    _write_sheet(ws_rejected, rejected)

    xlsx_path.parent.mkdir(parents=True, exist_ok=True)
    target_path = xlsx_path
    fallback_used = False
    try:
        wb.save(target_path)
    except PermissionError:  # the file is open in Excel, so Windows will not let us overwrite it
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        target_path = xlsx_path.with_name(f"{xlsx_path.stem}_{stamp}{xlsx_path.suffix}")
        wb.save(target_path)
        fallback_used = True
        log.warning("Could not overwrite %s (open in Excel?); wrote %s", xlsx_path, target_path)

    return ExportResult(
        path=target_path,
        fallback_used=fallback_used,
        sheet_counts={
            "Applied": len(applied),
            "Matched": len(matched),
            "Rejected": len(rejected),
        },
        synced_edits=synced_edits,
    )
