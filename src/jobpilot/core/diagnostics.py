"""Diagnostic checks for configuration, database, profile CVs, LLM API, and SMTP."""

from __future__ import annotations

import smtplib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from openai import OpenAI

from jobpilot.context import AppContext
from jobpilot.core.config import Settings, load_profile, load_settings
from jobpilot.core.errors import ConfigError, ProfileError
from jobpilot.core.logging import setup_logging

CheckStatus = Literal["PASS", "WARN", "FAIL"]


@dataclass(frozen=True)
class DiagnosticCheck:
    """Result of one health check, suitable for both CLI and UI display."""

    name: str
    status: CheckStatus
    detail: str
    fix: str = ""


def check_llm(settings: Settings) -> DiagnosticCheck:
    """Verify the AI key is set and accepted by the provider (lists models)."""
    api_key = settings.llm.api_key.get_secret_value().strip() if settings.llm.api_key else ""
    is_local = "localhost" in settings.llm.base_url or "127.0.0.1" in settings.llm.base_url
    if not api_key and not is_local:
        return DiagnosticCheck(
            name="LLM API key",
            status="FAIL",
            detail="JOBPILOT_LLM__API_KEY is empty in .env",
            fix="Add your AI provider API key in Settings or .env.",
        )
    try:
        client = OpenAI(
            base_url=settings.llm.base_url,
            api_key=api_key or "local",
            timeout=10.0,
            max_retries=0,
        )
        client.models.list()
        return DiagnosticCheck(
            name="LLM API",
            status="PASS",
            detail=f"Authenticated against {settings.llm.base_url}",
        )
    except Exception as exc:
        return DiagnosticCheck(
            name="LLM API",
            status="FAIL",
            detail=f"Connection/auth failed: {exc}",
            fix="Check your AI API key and base URL in Settings.",
        )


def check_smtp(settings: Settings) -> DiagnosticCheck:
    """Verify email server login once without sending anything."""
    user = settings.smtp.user.strip()
    password = settings.smtp.app_password.get_secret_value().strip()
    if not user or not password:
        return DiagnosticCheck(
            name="SMTP login",
            status="FAIL",
            detail="JOBPILOT_SMTP__USER or JOBPILOT_SMTP__APP_PASSWORD is empty in .env",
            fix="Enter your Gmail address and 16-character App Password in Settings.",
        )
    try:
        with smtplib.SMTP_SSL(settings.smtp.host, settings.smtp.port, timeout=10) as server:
            server.login(user, password)
        return DiagnosticCheck(
            name="SMTP login",
            status="PASS",
            detail=f"Logged in as {user}",
        )
    except Exception as exc:
        return DiagnosticCheck(
            name="SMTP login",
            status="FAIL",
            detail=f"SMTP login failed: {exc}",
            fix="Verify your Gmail address and App Password (requires 2-Step Verification).",
        )


def run_diagnostics(
    profile_name: str = "default",
    config_path: Path = Path("config.yaml"),
    *,
    llm_checker: Callable[[Settings], DiagnosticCheck] | None = None,
    smtp_checker: Callable[[Settings], DiagnosticCheck] | None = None,
) -> list[DiagnosticCheck]:
    """Run all system checks and return a list of DiagnosticCheck results."""
    checks: list[DiagnosticCheck] = []
    settings: Settings | None = None

    if not config_path.is_file():
        checks.append(
            DiagnosticCheck(
                name="Config (config.yaml)",
                status="FAIL",
                detail="Missing config.yaml. Run `jobpilot init` first.",
                fix="Complete the Setup Wizard or run `jobpilot init`.",
            )
        )
    else:
        try:
            settings = load_settings(config_path=config_path)
            setup_logging(settings.logs_dir)
            checks.append(
                DiagnosticCheck(
                    name="Config (config.yaml)",
                    status="PASS",
                    detail=f"Loaded (model={settings.llm.model})",
                )
            )
        except ConfigError as exc:
            checks.append(
                DiagnosticCheck(
                    name="Config (config.yaml)",
                    status="FAIL",
                    detail=str(exc),
                    fix="Fix the syntax or values in config.yaml.",
                )
            )

    if settings is not None:
        try:
            app_ctx = AppContext(settings)
            if app_ctx.repo.ping():
                mode = app_ctx.repo.journal_mode()
                checks.append(
                    DiagnosticCheck(
                        name="Database",
                        status="PASS",
                        detail=f"Connected (journal_mode={mode})",
                    )
                )
            else:
                checks.append(
                    DiagnosticCheck(
                        name="Database",
                        status="FAIL",
                        detail="Database ping returned false",
                        fix="Check database permissions or path.",
                    )
                )
        except Exception as exc:
            checks.append(
                DiagnosticCheck(
                    name="Database",
                    status="FAIL",
                    detail=str(exc),
                    fix="Ensure the data directory is writable.",
                )
            )

        try:
            profile = load_profile(profile_name, settings.profiles_dir)
            checks.append(
                DiagnosticCheck(
                    name="Profile",
                    status="PASS",
                    detail=f"Loaded '{profile_name}' ({profile.name})",
                )
            )
            if not profile.resumes:
                checks.append(
                    DiagnosticCheck(
                        name="CV files",
                        status="WARN",
                        detail="No resumes configured in profile.yaml",
                        fix="Upload at least one PDF CV in Settings.",
                    )
                )
            else:
                missing: list[str] = []
                for variant, rel_path in profile.resumes.items():
                    pdf_path = settings.profiles_dir / profile_name / rel_path
                    if not pdf_path.is_file():
                        missing.append(f"{variant} ({pdf_path})")
                if missing:
                    checks.append(
                        DiagnosticCheck(
                            name="CV files",
                            status="FAIL",
                            detail="Missing PDFs: " + ", ".join(missing),
                            fix="Upload the missing CV PDF(s) in Settings.",
                        )
                    )
                else:
                    checks.append(
                        DiagnosticCheck(
                            name="CV files",
                            status="PASS",
                            detail=f"{len(profile.resumes)} CV PDF(s) found",
                        )
                    )
        except ProfileError as exc:
            checks.append(
                DiagnosticCheck(
                    name="Profile",
                    status="FAIL",
                    detail=str(exc),
                    fix="Complete your profile in Setup or Settings.",
                )
            )

        checks.append((llm_checker or check_llm)(settings))
        checks.append((smtp_checker or check_smtp)(settings))

    return checks
