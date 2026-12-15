"""Jobs review routes: tabs, approve, edit, skip, and send approved."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse

from jobpilot.context import AppContext
from jobpilot.core.models import JobRecord, JobStatus
from jobpilot.pipeline.review import approve_job, edit_draft, skip_job
from jobpilot.ui.templating import render_template

router = APIRouter(prefix="/jobs")

_TAB_STATUSES: dict[str, list[JobStatus]] = {
    "waiting": [JobStatus.DRAFTED],
    "approved": [JobStatus.APPROVED],
    "sent": [JobStatus.APPLIED],
    "rejected": [JobStatus.LOW_MATCH, JobStatus.FILTERED_OUT, JobStatus.SKIPPED],
}


def _find_job(app_ctx: AppContext, job_id: int) -> JobRecord | None:
    for job in app_ctx.repo.list_all():
        if job.id == job_id:
            return job
    return None


@router.get("", response_class=HTMLResponse)
async def jobs_page(request: Request, tab: str = "waiting", sort: str = "new") -> HTMLResponse:
    """Render the Jobs review page with tabs in plain language, newest or oldest first."""
    active_tab = tab if tab in _TAB_STATUSES else "waiting"
    active_sort = sort if sort in {"new", "old"} else "new"
    settings = request.app.state.settings_loader()
    app_ctx = AppContext(settings)
    counts = app_ctx.repo.count_by_status()

    jobs: list[JobRecord] = []
    for st in _TAB_STATUSES[active_tab]:
        jobs.extend(app_ctx.repo.list_by_status(st))
    # Sort by the date jobpilot found each job; the id breaks ties.
    jobs.sort(key=lambda j: (j.created_at, j.id), reverse=(active_sort == "new"))

    tab_counts = {
        "waiting": counts.get(JobStatus.DRAFTED, 0),
        "approved": counts.get(JobStatus.APPROVED, 0),
        "sent": counts.get(JobStatus.APPLIED, 0),
        "rejected": (
            counts.get(JobStatus.LOW_MATCH, 0)
            + counts.get(JobStatus.FILTERED_OUT, 0)
            + counts.get(JobStatus.SKIPPED, 0)
        ),
    }

    sent_today = app_ctx.repo.count_applied_since(hours=24)
    ctx: dict[str, Any] = {
        "request": request,
        "csrf_token": request.app.state.csrf_token,
        "active_nav": "jobs",
        "active_tab": active_tab,
        "active_sort": active_sort,
        "tab_counts": tab_counts,
        "jobs": jobs,
        "dry_run": settings.sending.dry_run,
        "sent_today": sent_today,
        "daily_cap": settings.sending.daily_cap,
    }
    return render_template(request, "jobs.html", ctx)


@router.post("/{job_id}/approve", response_class=HTMLResponse)
async def job_approve(request: Request, job_id: int) -> HTMLResponse:
    """Approve a drafted job so it is ready to send."""
    settings = request.app.state.settings_loader()
    app_ctx = AppContext(settings)
    approve_job(app_ctx.repo, job_id)
    return HTMLResponse('<div class="notice notice-ok">Approved and queued to send.</div>')


@router.post("/{job_id}/edit", response_class=HTMLResponse)
async def job_edit(
    request: Request,
    job_id: int,
    subject: str = Form(...),
    body: str = Form(...),
) -> HTMLResponse:
    """Save edits to a drafted email and re-render its card."""
    settings = request.app.state.settings_loader()
    app_ctx = AppContext(settings)
    edit_draft(app_ctx.repo, job_id, subject=subject.strip(), body=body.strip())
    job = _find_job(app_ctx, job_id)
    if job is None:
        return HTMLResponse('<div class="notice notice-err">Job not found.</div>')
    return render_template(
        request,
        "partials/job_card.html",
        {
            "request": request,
            "job": job,
            "active_tab": "waiting",
            "saved_message": "Draft updated.",
        },
    )


@router.post("/{job_id}/skip", response_class=HTMLResponse)
async def job_skip(request: Request, job_id: int) -> HTMLResponse:
    """Skip a drafted job so it will not be sent."""
    settings = request.app.state.settings_loader()
    app_ctx = AppContext(settings)
    skip_job(app_ctx.repo, job_id, reason="skipped in UI review")
    return HTMLResponse('<div class="notice notice-muted">Skipped.</div>')


@router.post("/send", response_class=HTMLResponse)
async def send_approved_now(request: Request) -> HTMLResponse:
    """Send (or preview in practice mode) all approved applications within the daily cap."""
    settings = request.app.state.settings_loader()
    app_ctx = AppContext(settings)
    pipeline = request.app.state.pipeline_factory(app_ctx)
    live = not settings.sending.dry_run
    report = pipeline.send(live=live)
    if live:
        msg = f"Sent {report.sent} email(s). Failed: {report.failed}."
        cls = "notice-ok" if report.failed == 0 else "notice-warn"
    else:
        msg = f"Practice mode: previewed {report.previewed} email(s) (no real emails were sent)."
        cls = "notice-ok"
    return HTMLResponse(f'<div class="notice {cls}">{msg}</div>')
