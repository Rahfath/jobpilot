"""FastAPI application factory and local server launcher for `jobpilot ui`."""

from __future__ import annotations

import logging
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
from jobpilot.core.diagnostics import (
    DiagnosticCheck,
    check_llm,
    check_smtp,
    run_diagnostics,
)
from jobpilot.core.logging import setup_logging
from jobpilot.pipeline.runner import Pipeline
from jobpilot.ui.routes_dashboard import router as dashboard_router
from jobpilot.ui.routes_health import router as health_router
from jobpilot.ui.routes_history import router as history_router
from jobpilot.ui.routes_jobs import router as jobs_router
from jobpilot.ui.routes_logs import router as logs_router
from jobpilot.ui.routes_settings import CvSuggester, default_cv_suggester
from jobpilot.ui.routes_settings import router as settings_router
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
    config_path: Path = Path("config.yaml"),
    env_path: Path = Path(".env"),
    redirect_first_run: bool = False,
    llm_checker: Callable[[Settings], DiagnosticCheck] = check_llm,
    smtp_checker: Callable[[Settings], DiagnosticCheck] = check_smtp,
    diagnostics_runner: Callable[..., list[DiagnosticCheck]] = run_diagnostics,
    cv_suggester: CvSuggester = default_cv_suggester,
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
    app.state.shutting_down = False  # set when the server is stopping
    app.state.settings_loader = settings_loader
    app.state.pipeline_factory = pipeline_factory
    app.state.profile_name = profile_name
    app.state.config_path = config_path
    app.state.env_path = env_path
    app.state.redirect_first_run = redirect_first_run
    app.state.llm_checker = llm_checker
    app.state.smtp_checker = smtp_checker
    app.state.diagnostics_runner = diagnostics_runner
    app.state.cv_suggester = cv_suggester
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
    app.include_router(settings_router)
    app.include_router(health_router)
    app.include_router(logs_router)
    return app


def begin_shutdown(app: FastAPI) -> None:
    """Tell long-lived connections (the live feed) to finish, and wake them."""
    app.state.shutting_down = True
    app.state.worker.release_waiters()


def _wait_for_thread(thread: threading.Thread) -> None:
    """Block for a moment so Ctrl+C can be noticed between waits."""
    thread.join(0.5)


def serve_until_interrupted(
    server: Any,
    *,
    poll: Callable[[threading.Thread], None] = _wait_for_thread,
    on_stop: Callable[[], None] | None = None,
) -> None:
    """Run the web server on a background thread and stop it cleanly on Ctrl+C.

    Running uvicorn on the main thread makes Windows print a long, harmless traceback when you
    press Ctrl+C. Here the main thread only waits, so Ctrl+C just asks the server to finish.
    """
    thread = threading.Thread(target=server.run, name="jobpilot-ui-server", daemon=True)
    thread.start()
    try:
        while thread.is_alive():
            poll(thread)
    except KeyboardInterrupt:
        pass  # Ctrl+C: fall through and shut down
    finally:
        if on_stop is not None:
            on_stop()  # let open live-feed connections end before the server waits on them
        server.should_exit = True
        thread.join(timeout=10)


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
    # Same log file as the command line (data/logs/jobpilot.log in the app home folder), so
    # monitoring runs started from the UI can be diagnosed afterwards.
    setup_logging(settings.logs_dir)

    chosen_port = port or find_free_port()
    url = f"http://127.0.0.1:{chosen_port}"
    app = create_app(profile_name=profile_name, redirect_first_run=True)
    logging.getLogger(__name__).info("jobpilot UI started at %s (home: %s)", url, home)

    if open_browser:
        timer = threading.Timer(0.8, webbrowser.open, args=[url])
        timer.daemon = True
        timer.start()

    print(f"jobpilot is running at {url}  (press Ctrl+C to stop)")
    server = uvicorn.Server(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=chosen_port,
            log_level="warning",
            timeout_graceful_shutdown=3,  # never wait long for an open browser tab
        )
    )
    serve_until_interrupted(server, on_stop=lambda: begin_shutdown(app))
    app.state.worker.stop()  # end any monitoring that is still running
    logging.getLogger(__name__).info("jobpilot UI stopped")
    print("jobpilot stopped.")
