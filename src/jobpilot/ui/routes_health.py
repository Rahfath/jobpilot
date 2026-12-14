"""Health check page routes."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from jobpilot.core.config import Settings
from jobpilot.ui.templating import render_template

router = APIRouter(prefix="/health")


def _health_context(request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings_loader()
    profile_name: str = request.app.state.profile_name
    config_path: Path = request.app.state.config_path
    runner = request.app.state.diagnostics_runner
    checks = runner(
        profile_name=profile_name,
        config_path=config_path,
        llm_checker=request.app.state.llm_checker,
        smtp_checker=request.app.state.smtp_checker,
    )
    return {
        "request": request,
        "csrf_token": request.app.state.csrf_token,
        "active_nav": "health",
        "checks": checks,
        "dry_run": settings.sending.dry_run,
        "daily_cap": settings.sending.daily_cap,
    }


@router.get("", response_class=HTMLResponse)
async def health_page(request: Request) -> HTMLResponse:
    """Render the health check page with green/yellow/red items and plain fixes."""
    return render_template(request, "health.html", _health_context(request))


@router.post("/run", response_class=HTMLResponse)
async def health_run(request: Request) -> HTMLResponse:
    """Re-run all health checks and return the updated checklist fragment."""
    return render_template(request, "partials/health_list.html", _health_context(request))
