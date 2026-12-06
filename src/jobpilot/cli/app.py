"""Main Typer application for jobpilot."""
from __future__ import annotations

import shutil
import smtplib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import typer
from openai import OpenAI
from rich.console import Console
from rich.table import Table

from jobpilot.context import AppContext
from jobpilot.core.config import Settings, load_profile, load_settings
from jobpilot.core.errors import ConfigError, ProfileError
from jobpilot.core.logging import setup_logging
from jobpilot.core.models import JobStatus, SearchCriteria, WorkType
from jobpilot.pipeline.runner import Pipeline

app = typer.Typer(
    name="jobpilot",
    help=(
        "Discover email-apply jobs, score them against your CVs, "
        "draft tailored emails, and track applications."
    ),
    no_args_is_help=True,
)
console = Console()

_DEFAULT_PROFILE_YAML = """\
name: Your Name
phone: "+974 0000 0000"
linkedin: linkedin.com/in/your-handle
signature: |
  Best regards,
  Your Name
salary_policy: open_to_discussion   # drafts never state a figure
resumes:                            # variant name -> PDF in this folder
  web: cv_web.pdf
  marketing: cv_marketing.pdf
  it: cv_it.pdf
"""

_DEFAULT_ENV = """\
JOBPILOT_LLM__API_KEY=
JOBPILOT_SMTP__USER=you@gmail.com
JOBPILOT_SMTP__APP_PASSWORD=    # 16-character Gmail app password, needs 2-Step Verification
"""


@dataclass
class _CliState:
    profile: str = "default"


def _get_profile(ctx: typer.Context) -> str:
    obj = ctx.obj
    if isinstance(obj, _CliState):
        return obj.profile
    return "default"


@app.callback()
def main(
    ctx: typer.Context,
    profile: str = typer.Option(
        "default",
        "--profile",
        "-p",
        help="Candidate profile folder under profiles/.",
    ),
) -> None:
    """jobpilot CLI."""
    ctx.obj = _CliState(profile=profile)


def _copy_or_write(source: Path, dest: Path, fallback: str, *, force: bool) -> str:
    if dest.exists() and not force:
        return "exists"
    if source.is_file():
        shutil.copyfile(source, dest)
    else:
        dest.write_text(fallback, encoding="utf-8")
    return "created"


@app.command()
def init(
    ctx: typer.Context,
    force: bool = typer.Option(
        False, "--force", "-f", help="Overwrite existing config and profile templates."
    ),
) -> None:
    """Create folders, config.yaml, .env, profile template, and initialize the database."""
    profile_name = _get_profile(ctx)
    data_dir = Path("data")
    logs_dir = data_dir / "logs"
    profile_dir = Path("profiles") / profile_name

    data_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    profile_dir.mkdir(parents=True, exist_ok=True)

    results: list[tuple[str, str]] = [
        (str(data_dir), "ready"),
        (str(logs_dir), "ready"),
        (str(profile_dir), "ready"),
        (
            "config.yaml",
            _copy_or_write(
                Path("config.example.yaml"),
                Path("config.yaml"),
                "",
                force=force,
            ),
        ),
        (
            ".env",
            _copy_or_write(
                Path(".env.example"),
                Path(".env"),
                _DEFAULT_ENV,
                force=force,
            ),
        ),
    ]

    profile_yaml = profile_dir / "profile.yaml"
    if profile_yaml.exists() and not force:
        results.append((str(profile_yaml), "exists"))
    else:
        profile_yaml.write_text(_DEFAULT_PROFILE_YAML, encoding="utf-8")
        results.append((str(profile_yaml), "created"))

    settings = load_settings()
    setup_logging(settings.logs_dir)
    app_ctx = AppContext(settings)
    app_ctx.repo.ping()
    results.append((settings.database_url, "initialized"))

    table = Table(title="jobpilot init")
    table.add_column("Target", style="cyan")
    table.add_column("Status", style="green")
    for target, status in results:
        table.add_row(target, status)
    console.print(table)


@app.command()
def doctor(ctx: typer.Context) -> None:
    """Check config, CV files, database, SMTP login, and LLM key."""
    profile_name = _get_profile(ctx)
    checks: list[tuple[str, str, str]] = []
    has_failure = False

    def record(name: str, status: str, detail: str) -> None:
        nonlocal has_failure
        if status == "FAIL":
            has_failure = True
        checks.append((name, status, detail))

    settings: Settings | None = None
    config_path = Path("config.yaml")
    if not config_path.is_file():
        record("Config (config.yaml)", "FAIL", "Missing config.yaml. Run `jobpilot init` first.")
    else:
        try:
            settings = load_settings(config_path=config_path)
            setup_logging(settings.logs_dir)
            record("Config (config.yaml)", "PASS", f"Loaded (model={settings.llm.model})")
        except ConfigError as exc:
            record("Config (config.yaml)", "FAIL", str(exc))

    if settings is not None:
        try:
            app_ctx = AppContext(settings)
            if app_ctx.repo.ping():
                mode = app_ctx.repo.journal_mode()
                record("Database", "PASS", f"Connected (journal_mode={mode})")
            else:
                record("Database", "FAIL", "Database ping returned false")
        except Exception as exc:
            record("Database", "FAIL", str(exc))

        try:
            profile = load_profile(profile_name, settings.profiles_dir)
            record("Profile", "PASS", f"Loaded '{profile_name}' ({profile.name})")
            if not profile.resumes:
                record("CV files", "WARN", "No resumes configured in profile.yaml")
            else:
                missing: list[str] = []
                for variant, rel_path in profile.resumes.items():
                    pdf_path = settings.profiles_dir / profile_name / rel_path
                    if not pdf_path.is_file():
                        missing.append(f"{variant} ({pdf_path})")
                if missing:
                    record("CV files", "FAIL", "Missing PDFs: " + ", ".join(missing))
                else:
                    record("CV files", "PASS", f"{len(profile.resumes)} CV PDF(s) found")
        except ProfileError as exc:
            record("Profile", "FAIL", str(exc))

        _check_llm(settings, record)
        _check_smtp(settings, record)

    table = Table(title=f"jobpilot doctor (profile: {profile_name})")
    table.add_column("Check", style="cyan")
    table.add_column("Status")
    table.add_column("Details")

    style_map = {
        "PASS": "[green]PASS[/green]",
        "WARN": "[yellow]WARN[/yellow]",
        "FAIL": "[red]FAIL[/red]",
    }
    for name, status, detail in checks:
        table.add_row(name, style_map.get(status, status), detail)

    console.print(table)
    if has_failure:
        raise typer.Exit(code=1)


@app.command()
def discover(
    keyword: Annotated[
        list[str] | None,
        typer.Option("--keyword", "-k", help="Search keyword (repeatable)."),
    ] = None,
    country: Annotated[
        str | None,
        typer.Option("--country", help="Country filter (use 'worldwide' for no country filter)."),
    ] = None,
    work_type: Annotated[
        WorkType | None,
        typer.Option("--work-type", help="Work arrangement: any, remote, hybrid, onsite."),
    ] = None,
    days: Annotated[
        int | None,
        typer.Option("--days", min=1, max=60, help="Only postings from the last N days."),
    ] = None,
    results: Annotated[
        int | None,
        typer.Option("--results", min=1, max=500, help="Max results per keyword."),
    ] = None,
) -> None:
    """Fetch postings from configured job boards and store unseen ones."""
    settings = load_settings()
    setup_logging(settings.logs_dir)

    resolved_country: str | None
    if country is None:
        resolved_country = settings.search.country
    elif country.strip().casefold() in {"", "worldwide", "all", "none"}:
        resolved_country = None
    else:
        resolved_country = country.strip()

    criteria = SearchCriteria(
        keywords=keyword or settings.search.keywords,
        country=resolved_country,
        work_type=work_type or settings.search.work_type,
        posted_within_days=days or settings.search.posted_within_days,
        results_per_keyword=results or settings.search.results_per_keyword,
    )

    app_ctx = AppContext(settings)
    added = Pipeline(app_ctx).discover(criteria)
    counts = app_ctx.repo.count_by_status()
    total = sum(counts.values())

    table = Table(title="jobpilot discover")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")
    table.add_row("Keywords", ", ".join(criteria.keywords))
    table.add_row("Country", criteria.country or "worldwide")
    table.add_row("Work type", criteria.work_type.value)
    table.add_row("Posted within", f"{criteria.posted_within_days} day(s)")
    table.add_row("New jobs added", str(added))
    table.add_row("Total jobs in DB", str(total))
    console.print(table)


@app.command()
def match(
    ctx: typer.Context,
    work_type: Annotated[
        WorkType | None,
        typer.Option("--work-type", help="Work arrangement filter: any, remote, hybrid, onsite."),
    ] = None,
) -> None:
    """Screen new jobs with hard filters and score candidates against your CVs."""
    profile_name = _get_profile(ctx)
    settings = load_settings()
    setup_logging(settings.logs_dir)

    criteria = SearchCriteria(
        keywords=settings.search.keywords,
        country=settings.search.country,
        work_type=work_type or settings.search.work_type,
        posted_within_days=settings.search.posted_within_days,
        results_per_keyword=settings.search.results_per_keyword,
    )

    app_ctx = AppContext(settings)
    pipeline = Pipeline(app_ctx)
    screen_report = pipeline.screen(criteria)
    match_report = pipeline.match(profile_name=profile_name)

    console.print(
        f"Screened: [green]{screen_report.screened}[/green] kept, "
        f"[yellow]{screen_report.filtered_out}[/yellow] filtered out | "
        f"Embed dropped: [yellow]{match_report.pre_filtered}[/yellow] | "
        f"LLM scored: [cyan]{match_report.llm_scored}[/cyan] | "
        f"Matched: [green]{len(match_report.matched)}[/green]"
    )

    table = Table(title=f"jobpilot match (profile: {profile_name})")
    table.add_column("Score", justify="right", style="green")
    table.add_column("Title", style="cyan")
    table.add_column("Company")
    table.add_column("CV variant", style="magenta")
    table.add_column("Missing skills")

    for job in match_report.matched:
        table.add_row(
            str(job.match_score if job.match_score is not None else "-"),
            job.posting.title,
            job.posting.company,
            job.cv_variant or "-",
            ", ".join(job.missing_skills) if job.missing_skills else "-",
        )
    console.print(table)


@app.command()
def status(
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", min=1, max=100, help="Max rejection rows to display."),
    ] = 20,
) -> None:
    """Show job counts per status and recent filter rejection reasons."""
    settings = load_settings()
    setup_logging(settings.logs_dir)
    app_ctx = AppContext(settings)

    counts = app_ctx.repo.count_by_status()
    summary = Table(title="jobpilot status")
    summary.add_column("Status", style="cyan")
    summary.add_column("Count", justify="right", style="green")
    for st in JobStatus:
        count = counts.get(st, 0)
        if count:
            summary.add_row(st.value, str(count))
    if not counts:
        summary.add_row("(empty)", "0")
    console.print(summary)

    rejected = app_ctx.repo.list_by_status(JobStatus.FILTERED_OUT, limit=limit)
    if rejected:
        rej_table = Table(title=f"Filtered out (showing up to {limit})")
        rej_table.add_column("ID", justify="right", style="dim")
        rej_table.add_column("Company")
        rej_table.add_column("Title")
        rej_table.add_column("Reason", style="yellow")
        for job in rejected:
            rej_table.add_row(
                str(job.id),
                job.posting.company,
                job.posting.title,
                job.status_reason or "-",
            )
        console.print(rej_table)


def _check_llm(settings: Settings, record: Callable[[str, str, str], None]) -> None:
    api_key = settings.llm.api_key.get_secret_value().strip() if settings.llm.api_key else ""
    is_local = "localhost" in settings.llm.base_url or "127.0.0.1" in settings.llm.base_url
    if not api_key and not is_local:
        record("LLM API key", "FAIL", "JOBPILOT_LLM__API_KEY is empty in .env")
        return
    try:
        client = OpenAI(
            base_url=settings.llm.base_url,
            api_key=api_key or "local",
            timeout=10.0,
            max_retries=0,
        )
        client.models.list()
        record("LLM API", "PASS", f"Authenticated against {settings.llm.base_url}")
    except Exception as exc:
        record("LLM API", "FAIL", f"Connection/auth failed: {exc}")


def _check_smtp(settings: Settings, record: Callable[[str, str, str], None]) -> None:
    user = settings.smtp.user.strip()
    password = settings.smtp.app_password.get_secret_value().strip()
    if not user or not password:
        record(
            "SMTP login",
            "FAIL",
            "JOBPILOT_SMTP__USER or JOBPILOT_SMTP__APP_PASSWORD is empty in .env",
        )
        return
    try:
        with smtplib.SMTP_SSL(settings.smtp.host, settings.smtp.port, timeout=10) as server:
            server.login(user, password)
        record("SMTP login", "PASS", f"Logged in as {user}")
    except Exception as exc:
        record("SMTP login", "FAIL", f"SMTP login failed: {exc}")
