"""Dashboard, worker control, and live SSE event stream routes."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, RedirectResponse, StreamingResponse

from jobpilot.context import AppContext
from jobpilot.core.models import JobStatus
from jobpilot.sources import build_sources
from jobpilot.ui.templating import render_template
from jobpilot.ui.worker import MonitorWorker

router = APIRouter()


def _dashboard_counts(app_ctx: AppContext) -> dict[str, int]:
    counts = app_ctx.repo.count_by_status()
    found = sum(counts.values())
    matched = (
        counts.get(JobStatus.MATCHED, 0)
        + counts.get(JobStatus.DRAFTED, 0)
        + counts.get(JobStatus.APPROVED, 0)
        + counts.get(JobStatus.APPLIED, 0)
    )
    waiting = counts.get(JobStatus.DRAFTED, 0)
    approved = counts.get(JobStatus.APPROVED, 0)
    sent_today = app_ctx.repo.count_applied_since(hours=24)
    return {
        "found": found,
        "matched": matched,
        "waiting": waiting,
        "approved": approved,
        "sent_today": sent_today,
        "daily_cap": app_ctx.settings.sending.daily_cap,
    }


@router.get("/", response_model=None)
async def dashboard_page(request: Request) -> HTMLResponse | RedirectResponse:
    """Render the main dashboard, or redirect to the setup wizard on first run."""
    settings = request.app.state.settings_loader()
    if request.app.state.redirect_first_run:
        config_path = Path(request.app.state.config_path)
        profile_path = settings.profiles_dir / request.app.state.profile_name / "profile.yaml"
        if not config_path.is_file() or not profile_path.is_file():
            return RedirectResponse(url="/setup", status_code=302)

    app_ctx = AppContext(settings)
    worker: MonitorWorker = request.app.state.worker

    active_sources = [source.name for source in build_sources(settings.sources)]

    ctx: dict[str, Any] = {
        "request": request,
        "csrf_token": request.app.state.csrf_token,
        "active_nav": "dashboard",
        "counts": _dashboard_counts(app_ctx),
        "funnel": app_ctx.repo.funnel_counts(),
        "worker": worker.status_snapshot(),
        "events": list(reversed(worker.recent_events()))[:30],
        "dry_run": settings.sending.dry_run,
        "daily_cap": settings.sending.daily_cap,
        "active_sources": active_sources,
    }
    return render_template(request, "dashboard.html", ctx)


@router.post("/worker/start", response_class=HTMLResponse)
async def worker_start(request: Request) -> HTMLResponse:
    """Start the background monitoring worker and return the updated worker panel."""
    worker: MonitorWorker = request.app.state.worker
    worker.start()
    return render_template(
        request,
        "partials/worker_panel.html",
        {"request": request, "worker": worker.status_snapshot()},
    )


@router.post("/worker/stop", response_class=HTMLResponse)
async def worker_stop(request: Request) -> HTMLResponse:
    """Stop the background monitoring worker and return the updated worker panel."""
    worker: MonitorWorker = request.app.state.worker
    worker.stop()
    return render_template(
        request,
        "partials/worker_panel.html",
        {"request": request, "worker": worker.status_snapshot()},
    )


@router.post("/worker/check-now", response_class=HTMLResponse)
async def worker_check_now(request: Request) -> HTMLResponse:
    """Skip the wait between cycles and return the updated worker panel."""
    worker: MonitorWorker = request.app.state.worker
    worker.check_now()
    return render_template(
        request,
        "partials/worker_panel.html",
        {"request": request, "worker": worker.status_snapshot()},
    )


@router.get("/worker/status", response_class=HTMLResponse)
async def worker_status(request: Request) -> HTMLResponse:
    """Return the current worker status panel fragment."""
    worker: MonitorWorker = request.app.state.worker
    return render_template(
        request,
        "partials/worker_panel.html",
        {"request": request, "worker": worker.status_snapshot()},
    )


@router.get("/events")
async def event_stream(request: Request, once: bool = False) -> StreamingResponse:
    """Stream live worker events as Server-Sent Events (SSE)."""
    worker: MonitorWorker = request.app.state.worker

    async def _generate() -> AsyncIterator[str]:
        last_seq = 0
        # Send any buffered events immediately so the feed is populated on load.
        initial = worker.recent_events(after_seq=last_seq)
        for ev in initial:
            last_seq = ev.seq
            payload = json.dumps(
                {
                    "seq": ev.seq,
                    "time": ev.timestamp,
                    "kind": ev.kind,
                    "message": ev.message,
                    "detail": ev.detail,
                }
            )
            yield f"data: {payload}\n\n"

        if not initial:
            yield ": connected\n\n"

        if once:
            return

        # The loop also ends when the server is shutting down, so an open browser tab
        # cannot hold the shutdown (or touch a thread pool that is already closing).
        while not request.app.state.shutting_down:
            if await request.is_disconnected():
                break
            try:
                events = await asyncio.to_thread(worker.wait_for_events, last_seq, 2.0)
            except RuntimeError:  # the thread pool is closed: the server is stopping
                break
            if events:
                for ev in events:
                    last_seq = ev.seq
                    payload = json.dumps(
                        {
                            "seq": ev.seq,
                            "time": ev.timestamp,
                            "kind": ev.kind,
                            "message": ev.message,
                            "detail": ev.detail,
                        }
                    )
                    yield f"data: {payload}\n\n"
            else:
                yield ": keepalive\n\n"

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
