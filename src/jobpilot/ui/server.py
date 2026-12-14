"""FastAPI application factory and local server launcher for `jobpilot ui`."""

from __future__ import annotations

import os
import socket
import threading
import webbrowser
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from jobpilot.context import AppContext
from jobpilot.core.config import Settings, load_settings
from jobpilot.pipeline.runner import Pipeline
from jobpilot.ui.routes_dashboard import router as dashboard_router
from jobpilot.ui.routes_history import router as history_router
from jobpilot.ui.routes_jobs import router as jobs_router
from jobpilot.ui.security import generate_csrf_token, verify_request_security
from jobpilot.ui.worker import MonitorWorker

_UI_DIR = Path(__file__).resolve().parent


def resolve_app_home() -> Path:
    """Return the per-user folder where jobpilot stores config, data, and profiles."""
    override = os.environ.get("JOBPILOT_HOME", "").strip()
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return Path(local_app_data) / "jobpilot"
    return Path.home() / ".jobpilot"


def ensure_workspace_dirs(home: Path) -> None:
    """Ensure data, logs, and default profile folders exist in `home`."""
    (home / "data" / "logs").mkdir(parents=True, exist_ok=True)
    (home / "profiles" / "default").mkdir(parents=True, exist_ok=True)


def find_free_port() -> int:
    """Pick an unused TCP port on 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def create_app(
    *,
    settings_loader: Callable[[], Settings] = load_settings,
    pipeline_factory: Callable[[AppContext], Any] = Pipeline,
    worker: MonitorWorker | None = None,
    profile_name: str = "default",
) -> FastAPI:
    """Create the local FastAPI web app with CSRF/Origin protection and routes."""
    app = FastAPI(
        title="jobpilot",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        dependencies=[Depends(verify_request_security)],
    )
    app.state.csrf_token = generate_csrf_token()
    app.state.settings_loader = settings_loader
    app.state.pipeline_factory = pipeline_factory
    app.state.templates = Jinja2Templates(directory=str(_UI_DIR / "templates"))
    app.state.worker = worker or MonitorWorker(
        settings_loader=settings_loader,
        pipeline_factory=pipeline_factory,
        profile_name=profile_name,
    )

    app.mount("/static", StaticFiles(directory=str(_UI_DIR / "static")), name="static")
    app.include_router(dashboard_router)
    app.include_router(jobs_router)
    app.include_router(history_router)
    return app


def run_ui_server(
    *,
    port: int | None = None,
    open_browser: bool = True,
    profile_name: str = "default",
) -> None:
    """Switch to the app home folder, start uvicorn on 127.0.0.1, and open the browser."""
    import uvicorn

    home = resolve_app_home()
    ensure_workspace_dirs(home)
    os.chdir(home)

    # Ensure database schema exists on startup.
    settings = load_settings()
    AppContext(settings).repo.ping()

    chosen_port = port or find_free_port()
    url = f"http://127.0.0.1:{chosen_port}"
    app = create_app(profile_name=profile_name)

    if open_browser:
        timer = threading.Timer(0.8, webbrowser.open, args=[url])
        timer.daemon = True
        timer.start()

    uvicorn.run(app, host="127.0.0.1", port=chosen_port, log_level="warning")
