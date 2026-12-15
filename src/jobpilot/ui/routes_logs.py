"""Logs page: recent log lines for people who never see a console window."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, Response

from jobpilot.core.logview import LEVEL_FILTERS, masked_log_text, read_log_entries
from jobpilot.ui.templating import render_template

router = APIRouter(prefix="/logs")


def _log_path(request: Request) -> Path:
    settings = request.app.state.settings_loader()
    return Path(settings.logs_dir) / "jobpilot.log"


def _level(value: str) -> str:
    return value if value in LEVEL_FILTERS else "all"


@router.get("", response_class=HTMLResponse)
async def logs_page(request: Request, level: str = "all") -> HTMLResponse:
    """Render the Logs page with the latest messages."""
    settings = request.app.state.settings_loader()
    chosen = _level(level)
    context: dict[str, Any] = {
        "request": request,
        "csrf_token": request.app.state.csrf_token,
        "active_nav": "logs",
        "level": chosen,
        "entries": read_log_entries(_log_path(request), level=chosen),
        "dry_run": settings.sending.dry_run,
        "daily_cap": settings.sending.daily_cap,
    }
    return render_template(request, "logs.html", context)


@router.get("/list", response_class=HTMLResponse)
async def logs_list(request: Request, level: str = "all") -> HTMLResponse:
    """Just the list of messages, refreshed in place while a cycle runs."""
    chosen = _level(level)
    context: dict[str, Any] = {
        "request": request,
        "entries": read_log_entries(_log_path(request), level=chosen),
    }
    return render_template(request, "partials/log_list.html", context)


@router.get("/download")
async def logs_download(request: Request) -> Response:
    """The end of the log file as plain text, with secrets masked."""
    return Response(
        content=masked_log_text(_log_path(request)),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="jobpilot-log.txt"'},
    )
