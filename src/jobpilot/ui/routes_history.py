"""History routes: sent applications, My status / Notes editing, and Excel download."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import FileResponse, HTMLResponse

from jobpilot.context import AppContext
from jobpilot.core.models import JobStatus
from jobpilot.pipeline.review import update_history_notes
from jobpilot.ui.templating import render_template

router = APIRouter(prefix="/history")


@router.get("", response_class=HTMLResponse)
async def history_page(request: Request) -> HTMLResponse:
    """Render sent applications with editable My status and Notes."""
    settings = request.app.state.settings_loader()
    app_ctx = AppContext(settings)
    applied_jobs = app_ctx.repo.list_by_status(JobStatus.APPLIED)
    applied_jobs.reverse()  # newest first

    ctx: dict[str, Any] = {
        "request": request,
        "csrf_token": request.app.state.csrf_token,
        "active_nav": "history",
        "jobs": applied_jobs,
        "dry_run": settings.sending.dry_run,
        "daily_cap": settings.sending.daily_cap,
    }
    return render_template(request, "history.html", ctx)


@router.post("/{job_id}/notes", response_class=HTMLResponse)
async def save_history_notes(
    request: Request,
    job_id: int,
    my_status: str = Form(""),
    notes: str = Form(""),
) -> HTMLResponse:
    """Persist user edits to My status and Notes for a sent application."""
    settings = request.app.state.settings_loader()
    app_ctx = AppContext(settings)
    update_history_notes(app_ctx.repo, job_id, my_status=my_status, notes=notes)
    return HTMLResponse('<span class="badge badge-ok">Saved</span>')


@router.get("/export")
async def export_excel(request: Request) -> FileResponse:
    """Sync and download applications.xlsx."""
    settings = request.app.state.settings_loader()
    app_ctx = AppContext(settings)
    pipeline = request.app.state.pipeline_factory(app_ctx)
    result = pipeline.export()
    return FileResponse(
        path=result.path,
        filename="applications.xlsx",
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
