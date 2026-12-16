"""Background monitoring worker for the local web UI."""

from __future__ import annotations

import logging
import threading
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from filelock import FileLock, Timeout

from jobpilot.cli.wizard import default_answers
from jobpilot.context import AppContext
from jobpilot.core.config import Settings, load_settings
from jobpilot.core.models import EmailDraft, JobRecord
from jobpilot.pipeline.cycle import run_cycle_stages
from jobpilot.pipeline.runner import Pipeline
from jobpilot.sources import build_sources

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class WorkerEvent:
    """One live-feed event emitted by the background worker."""

    seq: int
    timestamp: str
    kind: str  # info, stage, match, draft, send, error
    message: str
    detail: str = ""


class MonitorWorker:
    """Runs the jobpilot watch loop on a background thread with start/stop controls."""

    def __init__(
        self,
        *,
        settings_loader: Callable[[], Settings] = load_settings,
        pipeline_factory: Callable[[AppContext], Any] = Pipeline,
        lock_path: Path = Path("data/jobpilot.lock"),
        interval_seconds: int = 1800,
        profile_name: str = "default",
    ) -> None:
        self._settings_loader = settings_loader
        self._pipeline_factory = pipeline_factory
        self._lock_path = lock_path
        self._interval_seconds = interval_seconds
        self._profile_name = profile_name

        self._cond = threading.Condition()
        self._stop_event = threading.Event()
        self._wake_event = threading.Event()  # set by stop() or check_now() to end the wait
        self._force_next = False  # True when the next cycle was requested with "Check now"
        self._thread: threading.Thread | None = None
        self._send_thread: threading.Thread | None = None
        self._send_stop = threading.Event()  # interrupts the wait between emails
        self._running = False
        self._current_stage = "Idle"
        self._last_error: str | None = None
        self._cycles_completed = 0
        self._seq = 0
        self._events: deque[WorkerEvent] = deque(maxlen=200)

    @property
    def is_running(self) -> bool:
        with self._cond:
            return self._running

    def status_snapshot(self) -> dict[str, Any]:
        """Return a thread-safe snapshot of worker state for templates."""
        with self._cond:
            return {
                "running": self._running,
                "stage": self._current_stage,
                "last_error": self._last_error,
                "cycles_completed": self._cycles_completed,
            }

    def recent_events(self, after_seq: int = 0) -> list[WorkerEvent]:
        """Return buffered events with seq > after_seq."""
        with self._cond:
            return [e for e in self._events if e.seq > after_seq]

    def wait_for_events(self, after_seq: int, timeout: float = 15.0) -> list[WorkerEvent]:
        """Block until new events arrive after `after_seq` or timeout elapses."""
        with self._cond:
            events = [e for e in self._events if e.seq > after_seq]
            if not events:
                self._cond.wait(timeout=timeout)
                events = [e for e in self._events if e.seq > after_seq]
            return events

    def release_waiters(self) -> None:
        """Wake anything blocked in wait_for_events (used when the server is shutting down)."""
        with self._cond:
            self._cond.notify_all()

    def emit(self, kind: str, message: str, detail: str = "") -> WorkerEvent:
        """Append an event and wake all SSE listeners."""
        with self._cond:
            self._seq += 1
            ev = WorkerEvent(
                seq=self._seq,
                timestamp=datetime.now().strftime("%H:%M:%S"),
                kind=kind,
                message=message,
                detail=detail,
            )
            self._events.append(ev)
            self._cond.notify_all()
            return ev

    def start(self) -> bool:
        """Start monitoring in a background thread. Returns False if already running."""
        with self._cond:
            if self._running:
                return False
            self._stop_event.clear()
            self._wake_event.clear()
            self._force_next = False
            self._running = True
            self._last_error = None
            self._current_stage = "Starting..."
            self._thread = threading.Thread(
                target=self._run_loop,
                name="jobpilot-monitor",
                daemon=True,
            )
            self._thread.start()
        return True

    def stop(self, timeout: float = 5.0) -> bool:
        """Signal the worker to stop and wait briefly for it to exit."""
        self._send_stop.set()
        with self._cond:
            if not self._running:
                return False
            self._stop_event.set()
            self._wake_event.set()
            thread = self._thread
            self._cond.notify_all()
        if thread is not None and thread.is_alive():
            thread.join(timeout=timeout)
        with self._cond:
            self._running = False
            self._current_stage = "Idle"
            self._cond.notify_all()
        self.emit("info", "Monitoring stopped.")
        return True

    def send_in_background(self, settings: Settings) -> bool:
        """Send approved emails on a background thread so the web server stays responsive.

        Returns False when a send is already in progress. Takes the same file lock as the
        monitoring cycle, so the two can never email the same job twice.
        """
        with self._cond:
            if self._send_thread is not None and self._send_thread.is_alive():
                return False
            self._send_stop.clear()
            self._send_thread = threading.Thread(
                target=self._send_run,
                args=(settings,),
                name="jobpilot-send",
                daemon=True,
            )
            self._send_thread.start()
        return True

    @property
    def is_sending(self) -> bool:
        with self._cond:
            return self._send_thread is not None and self._send_thread.is_alive()

    def _send_run(self, settings: Settings) -> None:
        live = not settings.sending.dry_run
        try:
            self._lock_path.parent.mkdir(parents=True, exist_ok=True)
            with FileLock(str(self._lock_path), timeout=0):
                pipeline = self._pipeline_factory(AppContext(settings))
                report = pipeline.send(
                    live=live,
                    stop_event=self._send_stop,
                    on_wait=lambda secs: self.emit(
                        "send", f"Waited {int(secs)}s before the next email."
                    ),
                )
            if live:
                self.emit("send", f"Sent {report.sent} email(s). Failed: {report.failed}.")
            else:
                self.emit("send", f"Practice mode: previewed {report.previewed} email(s).")
        except Timeout:
            self.emit("error", "Send skipped: a monitoring cycle is running. Try again after it.")
        except Exception as exc:
            log.exception("Background send failed")
            self.emit("error", f"Sending failed: {exc}")

    def check_now(self) -> bool:
        """Skip the remaining wait and start the next cycle now.

        Does nothing (returns False) unless monitoring is running and waiting between cycles.
        The forced cycle also ignores each site's own minimum wait.
        """
        with self._cond:
            if not self._running or not self._current_stage.startswith("Waiting"):
                return False
            self._force_next = True
            self._current_stage = "Starting next cycle..."
        self.emit("info", "Checking now (skipping the wait).")
        self._wake_event.set()
        return True

    def _set_stage(self, stage: str) -> None:
        with self._cond:
            self._current_stage = stage
        self.emit("stage", stage)

    def _on_match(self, job: JobRecord) -> None:
        score = f"{job.match_score}%" if job.match_score is not None else "-"
        self.emit(
            "match",
            f"Matched ({score}): {job.posting.title} at {job.posting.company}",
            detail=job.posting.url or "",
        )

    def _on_draft(self, job: JobRecord, draft: EmailDraft, approved: bool) -> None:
        if approved:
            self.emit(
                "draft",
                f"Auto-approved email for {job.posting.title} ({draft.to})",
            )
        else:
            self.emit(
                "draft",
                f"Email waiting for your approval: {job.posting.title} ({draft.to})",
            )

    def _run_loop(self) -> None:
        try:
            settings = self._settings_loader()
            mode_label = (
                "practice mode (no emails sent)" if settings.sending.dry_run else "LIVE mode"
            )
            self.emit("info", f"Monitoring started in {mode_label}.")

            sources = build_sources(settings.sources)
            if not sources:
                self.emit("error", "No job sites are enabled in Settings.")
                with self._cond:
                    self._last_error = "No job sites configured."
                return

            answers = default_answers(settings)
            criteria = answers.to_criteria(settings.search.results_per_keyword)
            effective_live = not settings.sending.dry_run

            self._lock_path.parent.mkdir(parents=True, exist_ok=True)
            file_lock = FileLock(str(self._lock_path), timeout=0)
            app_ctx = AppContext(settings)
            pipeline = self._pipeline_factory(app_ctx)

            force = False
            while not self._stop_event.is_set():
                try:
                    with file_lock:
                        result = run_cycle_stages(
                            pipeline,
                            criteria,
                            self._profile_name,
                            answers.min_llm_score,
                            respect_intervals=not force,
                            on_stage=self._set_stage,
                            on_match=self._on_match,
                            on_draft=self._on_draft,
                        )
                        self._set_stage("Sending approved emails...")
                        sent = pipeline.send(live=effective_live, stop_event=self._stop_event)
                        pipeline.export()

                    with self._cond:
                        self._cycles_completed += 1
                        cycle_num = self._cycles_completed
                        self._last_error = None
                    self.emit(
                        "info",
                        f"Cycle {cycle_num} complete: {result.added} found, "
                        f"{len(result.match.matched)} matched, "
                        f"{sent.sent} sent, {sent.previewed} previewed.",
                    )
                except Timeout:
                    self.emit("info", "Cycle skipped: another jobpilot command is running.")
                except Exception as exc:
                    log.exception("UI worker cycle failed")
                    with self._cond:
                        self._last_error = str(exc)
                    self.emit("error", f"Cycle failed: {exc}")

                if self._stop_event.is_set():
                    break
                self._set_stage("Waiting for next cycle...")
                self._wake_event.wait(timeout=self._interval_seconds)
                with self._cond:
                    force = self._force_next and not self._stop_event.is_set()
                    self._force_next = False
                self._wake_event.clear()
        except Exception as exc:
            log.exception("UI worker crashed")
            with self._cond:
                self._last_error = str(exc)
            self.emit("error", f"Monitoring error: {exc}")
        finally:
            with self._cond:
                self._running = False
                self._current_stage = "Idle"
                self._cond.notify_all()
