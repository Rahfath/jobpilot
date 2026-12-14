"""Main Typer application for jobpilot."""

from __future__ import annotations

import logging
import random
import shutil
import smtplib
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

import click
import typer
from filelock import FileLock, Timeout
from openai import OpenAI
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.table import Table

from jobpilot.cli.wizard import (
    default_answers,
    load_last_run,
    prompt_run_answers,
    save_last_run,
)
from jobpilot.context import AppContext
from jobpilot.core.config import Settings, load_profile, load_settings
from jobpilot.core.errors import ConfigError, ProfileError
from jobpilot.core.logging import setup_logging
from jobpilot.core.models import EmailDraft, JobRecord, JobStatus, SearchCriteria, WorkType
from jobpilot.pipeline.runner import DraftReport, MatchReport, Pipeline, ScreenReport
from jobpilot.sources import build_sources

# Looked up through the module so tests can replace it and skip real waiting.
_sleep = time.sleep

app = typer.Typer(
    name="jobpilot",
    help=(
        "Discover email-apply jobs, score them against your CVs, "
        "draft tailored emails, and track applications."
    ),
    no_args_is_help=True,
)
console = Console()  # shared Rich console for all coloured output and tables

# Starter profile written by `jobpilot init`. The user edits it to add their details.
_DEFAULT_PROFILE_YAML = """\
name: Your Name
email: you@example.com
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

# Starter .env written by `jobpilot init` if .env.example is missing.
# Nested settings use "__", e.g. JOBPILOT_SMTP__USER sets smtp.user.
_DEFAULT_ENV = """\
JOBPILOT_LLM__API_KEY=
JOBPILOT_SMTP__USER=you@gmail.com
JOBPILOT_SMTP__APP_PASSWORD=    # 16-character Gmail app password, needs 2-Step Verification
"""


@dataclass
class _CliState:
    """Values shared by every command, set by the top-level --profile option."""

    profile: str = "default"


def _get_profile(ctx: typer.Context) -> str:
    """Return the profile chosen with --profile (or 'default')."""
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
    ctx.obj = _CliState(profile=profile)  # pass the profile choice to the commands


def _copy_or_write(source: Path, dest: Path, fallback: str, *, force: bool) -> str:
    """Copy a template file to dest, or write the fallback text if the template is missing.

    Returns "exists" and changes nothing if dest is already there (unless force is True).
    """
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
    app_ctx.repo.ping()  # creates the database file and tables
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
        """Store one check result. Any FAIL makes the command exit with code 1."""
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

    # Command-line values win; anything not given falls back to config.yaml.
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
    sent_24h = app_ctx.repo.count_applied_since(hours=24)
    summary = Table(title="jobpilot status")
    summary.add_column("Status", style="cyan")
    summary.add_column("Count", justify="right", style="green")
    for st in JobStatus:
        count = counts.get(st, 0)
        if count:
            summary.add_row(st.value, str(count))
    if not counts:
        summary.add_row("(empty)", "0")
    summary.add_row("Sent (last 24h)", f"{sent_24h} / {settings.sending.daily_cap}")
    console.print(summary)

    failed_jobs = app_ctx.repo.list_by_status(JobStatus.FAILED, limit=limit)
    if failed_jobs:
        fail_table = Table(title=f"Recent failures (showing up to {limit})")
        fail_table.add_column("ID", justify="right", style="dim")
        fail_table.add_column("Company")
        fail_table.add_column("Title")
        fail_table.add_column("Error", style="red")
        for job in failed_jobs:
            fail_table.add_row(
                str(job.id),
                job.posting.company,
                job.posting.title,
                job.status_reason or "-",
            )
        console.print(fail_table)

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


def _interactive_review(app_ctx: AppContext) -> tuple[int, int]:
    """Show each drafted email and ask approve / edit / skip / quit.

    Returns (approved count, skipped count). Approved jobs move to APPROVED, ready to send.
    """
    jobs = app_ctx.repo.list_by_status(JobStatus.DRAFTED)
    if not jobs:
        console.print("[yellow]No drafted applications waiting for review.[/yellow]")
        return 0, 0

    approved = 0
    skipped = 0
    for idx, job in enumerate(jobs, start=1):
        if job.draft is None:
            continue
        subject = job.draft.subject
        body = job.draft.body
        while True:
            header = (
                f"[bold]To:[/bold] {job.draft.to}\n"
                f"[bold]Subject:[/bold] {subject}\n"
                f"[bold]Attachment:[/bold] {job.draft.attachment.name}\n"
                f"[bold]Score:[/bold] {job.match_score or '-'} | "
                f"[bold]Variant:[/bold] {job.cv_variant or '-'}\n\n"
                f"{body}"
            )
            console.print(
                Panel(
                    header,
                    title=f"[{idx}/{len(jobs)}] {job.posting.title} @ {job.posting.company}",
                    border_style="cyan",
                )
            )
            choice = (
                typer.prompt("[a]pprove / [e]dit / [s]kip / [q]uit", default="a").strip().lower()
            )
            if choice in {"a", "approve"}:
                app_ctx.repo.set_status(job.id, JobStatus.APPROVED)
                approved += 1
                break
            if choice in {"e", "edit"}:
                # Opens your text editor with the subject on the first line, then saves changes.
                edited = click.edit(f"Subject: {subject}\n\n{body}")
                if edited is not None:
                    lines = edited.splitlines()
                    if lines and lines[0].lower().startswith("subject:"):
                        subject = lines[0].split(":", 1)[1].strip() or subject
                        body = "\n".join(lines[1:]).lstrip("\n")
                    else:
                        body = edited.strip()
                    app_ctx.repo.update_draft(job.id, subject=subject, body=body)
                continue
            if choice in {"s", "skip"}:
                app_ctx.repo.set_status(job.id, JobStatus.SKIPPED, reason="skipped in review")
                skipped += 1
                break
            if choice in {"q", "quit"}:
                console.print(
                    f"Review paused. Approved: [green]{approved}[/green], "
                    f"Skipped: [yellow]{skipped}[/yellow]."
                )
                return approved, skipped
            console.print("[red]Invalid choice. Enter a, e, s, or q.[/red]")

    console.print(
        f"Review complete. Approved: [green]{approved}[/green], "
        f"Skipped: [yellow]{skipped}[/yellow]."
    )
    return approved, skipped


@app.command()
def review(ctx: typer.Context) -> None:
    """Draft emails for matched jobs, then approve, edit, skip, or quit interactively."""
    profile_name = _get_profile(ctx)
    settings = load_settings()
    setup_logging(settings.logs_dir)
    app_ctx = AppContext(settings)

    draft_report = Pipeline(app_ctx).draft(profile_name=profile_name)
    if draft_report.drafted or draft_report.auto_approved or draft_report.failed:
        console.print(
            f"Drafted: [cyan]{draft_report.drafted}[/cyan] | "
            f"Auto-approved: [green]{draft_report.auto_approved}[/green] | "
            f"Failed: [red]{draft_report.failed}[/red]"
        )

    _interactive_review(app_ctx)


@app.command()
def send(
    live: Annotated[
        bool,
        typer.Option("--live", help="Actually send emails via SMTP (default is dry-run)."),
    ] = False,
    max_count: Annotated[
        int | None,
        typer.Option("--max", min=1, help="Maximum number of approved emails to send."),
    ] = None,
) -> None:
    """Preview or send approved applications within the rolling 24h daily cap."""
    settings = load_settings()
    setup_logging(settings.logs_dir)
    app_ctx = AppContext(settings)

    effective_live = live or (not settings.sending.dry_run)
    report = Pipeline(app_ctx).send(live=effective_live, max_count=max_count)

    table = Table(title="jobpilot send")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")
    table.add_row("Mode", "[red]LIVE[/red]" if effective_live else "[yellow]DRY-RUN[/yellow]")
    table.add_row("Previewed", str(report.previewed))
    table.add_row("Sent", str(report.sent))
    table.add_row("Failed", str(report.failed))
    console.print(table)


@app.command()
def export() -> None:
    """Sync edits from applications.xlsx and rebuild the Excel tracker."""
    settings = load_settings()
    setup_logging(settings.logs_dir)
    app_ctx = AppContext(settings)

    result = Pipeline(app_ctx).export()
    if result.fallback_used:
        console.print(
            f"[yellow]Warning: target file was locked; wrote {result.path} instead.[/yellow]"
        )

    table = Table(title="jobpilot export")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")
    table.add_row("File", str(result.path))
    table.add_row("Synced edits", str(result.synced_edits))
    for sheet, count in result.sheet_counts.items():
        table.add_row(f"Sheet: {sheet}", str(count))
    console.print(table)


@app.command()
def portal(
    ctx: typer.Context,
    max_count: Annotated[
        int | None,
        typer.Option("--max", min=1, help="Maximum number of portal applications this session."),
    ] = None,
) -> None:
    """Apply to matched jobs on Greenhouse/Lever (or any form) in a visible browser.

    The form is filled for you, then paused: check it, solve any CAPTCHA or login,
    and press Enter to submit. Needs `uv sync --extra portal`.
    """
    from jobpilot.core.errors import PortalError
    from jobpilot.delivery.portal.applier import PortalApplier
    from jobpilot.delivery.portal.base import PortalAdapter, PortalApplication
    from jobpilot.delivery.portal.generic import GenericAdapter
    from jobpilot.delivery.portal.greenhouse import GreenhouseAdapter
    from jobpilot.delivery.portal.lever import LeverAdapter
    from jobpilot.delivery.portal.session import browser_page
    from jobpilot.matching.resumes import extract_pdf_text

    profile_name = _get_profile(ctx)
    settings = load_settings()
    setup_logging(settings.logs_dir)
    app_ctx = AppContext(settings)
    profile = load_profile(profile_name, settings.profiles_dir)
    if not profile.resumes:
        console.print("[red]No resumes configured in the profile.[/red]")
        raise typer.Exit(code=1)

    jobs = [
        j
        for j in app_ctx.repo.list_by_status(JobStatus.MATCHED)
        if j.posting.url and not j.posting.emails
    ]
    if max_count is not None:
        jobs = jobs[:max_count]
    if not jobs:
        console.print(
            "[yellow]No matched portal jobs. Set filters.allow_portal_jobs: true, "
            "then run discover and match.[/yellow]"
        )
        return

    adapters: list[PortalAdapter] = [
        GreenhouseAdapter(),
        LeverAdapter(),
        GenericAdapter(app_ctx.llm),
    ]

    def build_application(job: JobRecord) -> PortalApplication:
        """Collect the candidate's details and CV for one job, ready to type into a form."""
        # Use the CV the matcher picked, or the first CV if none is recorded.
        rel = profile.resumes.get(job.cv_variant or "") or next(iter(profile.resumes.values()))
        resume = settings.profiles_dir / profile_name / rel
        try:
            from jobpilot.compose.writer import DraftWriter

            note = DraftWriter(app_ctx.llm).cover_note(job, profile, extract_pdf_text(resume))
        except Exception:  # a missing cover note must not block the application
            note = ""
        return PortalApplication(
            name=profile.name,
            email=profile.email or settings.smtp.user,
            phone=profile.phone,
            linkedin=profile.linkedin,
            resume=resume,
            cover_note=note,
        )

    def confirm(job: JobRecord) -> str:
        """Pause so you can check the filled form. Returns submit, skip or quit."""
        console.print(
            Panel(
                f"{job.posting.title} @ {job.posting.company}\n{job.posting.url}\n\n"
                "Form filled. Check it in the browser, then decide.",
                border_style="cyan",
            )
        )
        choice = typer.prompt("Enter = submit, [s]kip, [q]uit", default="", show_default=False)
        return {"s": "skip", "q": "quit"}.get(choice.strip().lower()[:1], "submit")

    applier = PortalApplier(
        adapters,
        app_ctx.repo,
        lambda site: browser_page(site, settings.portal.state_dir),
        confirm,
    )
    try:
        report = applier.apply(jobs, build_application)
    except PortalError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    table = Table(title="jobpilot portal")
    table.add_column("Metric", style="cyan")
    table.add_column("Value", style="green")
    table.add_row("Applied", str(report.applied))
    table.add_row("Skipped", str(report.skipped))
    table.add_row("Failed", str(report.failed))
    table.add_row("Unsupported", str(report.unsupported))
    console.print(table)


@app.command()
def run(
    ctx: typer.Context,
    last: Annotated[
        bool,
        typer.Option("--last", help="Reuse answers from the previous run."),
    ] = False,
    yes: Annotated[
        bool,
        typer.Option("--yes", "-y", help="Non-interactive mode for scheduled runs."),
    ] = False,
    live: Annotated[
        bool,
        typer.Option("--live", help="Actually send approved emails via SMTP."),
    ] = False,
    max_count: Annotated[
        int | None,
        typer.Option("--max", min=1, help="Maximum number of approved emails to send."),
    ] = None,
) -> None:
    """Run the full pipeline: discover -> filter -> match -> draft -> review -> send -> export."""
    profile_name = _get_profile(ctx)
    settings = load_settings()
    setup_logging(settings.logs_dir)

    # Lock file: a second run started while this one is going fails at once (timeout=0).
    lock_path = Path("data/jobpilot.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(lock_path), timeout=0)
    try:
        with lock:
            # Where the answers come from: --last reuses the previous run, --yes uses config
            # defaults with no questions, otherwise the questions are asked and saved.
            defaults = load_last_run() or default_answers(settings)
            if last:
                answers = defaults
            elif yes:
                answers = default_answers(settings)
            else:
                answers = prompt_run_answers(defaults)
                save_last_run(answers)

            criteria = answers.to_criteria(settings.search.results_per_keyword)
            app_ctx = AppContext(settings)
            pipeline = Pipeline(app_ctx)

            with Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                console=console,
            ) as progress:
                task = progress.add_task("Discovering jobs...", total=None)
                cycle = _run_stages(
                    pipeline,
                    criteria,
                    profile_name,
                    answers.min_llm_score,
                    on_stage=lambda text: progress.update(task, description=text),
                )
            added = cycle.added
            screen_report = cycle.screen
            match_report = cycle.match
            draft_report = cycle.draft

            if not yes and settings.sending.require_review:
                _interactive_review(app_ctx)

            effective_live = live or (not settings.sending.dry_run)
            send_report = pipeline.send(live=effective_live, max_count=max_count)
            export_result = pipeline.export()

            summary_lines = [
                f"[bold]Discovered:[/bold] {added} new",
                (
                    f"[bold]Screened:[/bold] {screen_report.screened} kept, "
                    f"{screen_report.filtered_out} filtered out"
                ),
                (
                    f"[bold]Matched:[/bold] {len(match_report.matched)} matched "
                    f"({match_report.pre_filtered} below embed threshold)"
                ),
                (
                    f"[bold]Drafted:[/bold] {draft_report.drafted} drafted, "
                    f"{draft_report.auto_approved} auto-approved"
                ),
                (
                    f"[bold]Send ({'LIVE' if effective_live else 'DRY-RUN'}):[/bold] "
                    f"{send_report.sent} sent, {send_report.previewed} previewed, "
                    f"{send_report.failed} failed"
                ),
                f"[bold]Exported:[/bold] {export_result.path}",
            ]
            console.print(
                Panel(
                    "\n".join(summary_lines),
                    title=f"jobpilot run complete (profile: {profile_name})",
                    border_style="green",
                )
            )
    except Timeout as exc:
        console.print("[red]Another jobpilot run is already in progress.[/red]")
        raise typer.Exit(code=1) from exc


def _show_match(job: JobRecord) -> None:
    """Print one matched job as soon as it is found (used by `watch`)."""
    contact = job.posting.emails[0] if job.posting.emails else "no apply email"
    console.print(
        f"[green]MATCH[/green] {job.match_score or '-':>3} | "
        f"{escape(job.posting.title)} @ {escape(job.posting.company)} | "
        f"CV: {job.cv_variant or '-'} | {escape(contact)}"
    )
    if job.posting.url:
        console.print(f"      {escape(job.posting.url)}")


def _show_draft(job: JobRecord, draft: EmailDraft, approved: bool) -> None:
    """Print that a draft is ready, and whether it is waiting for you (used by `watch`)."""
    if approved:
        console.print(f"      [cyan]draft auto-approved[/cyan] for {escape(draft.to)}")
    else:
        console.print(
            f"      [yellow]draft waiting for your review[/yellow] "
            f"({escape(draft.to)}): run `jobpilot review`"
        )


@dataclass(frozen=True)
class _CycleResult:
    """Everything one pass through discover -> draft produced, for the summaries."""

    added: int
    screen: ScreenReport
    match: MatchReport
    draft: DraftReport


def _run_stages(
    pipeline: Pipeline,
    criteria: SearchCriteria,
    profile_name: str,
    min_llm_score: int,
    *,
    respect_intervals: bool = False,
    on_stage: Callable[[str], None] | None = None,
    on_match: Callable[[JobRecord], None] | None = None,
    on_draft: Callable[[JobRecord, EmailDraft, bool], None] | None = None,
) -> _CycleResult:
    """Run discover -> screen -> match -> draft once. Shared by `run` and `watch`.

    on_stage is told the name of each stage before it starts, so `run` can update its progress bar.
    on_match and on_draft are called the moment each job is matched or drafted (live display).
    """
    notify = on_stage or (lambda _text: None)
    notify("Discovering jobs...")
    added = pipeline.discover(criteria, respect_intervals=respect_intervals)
    notify("Filtering postings...")
    screen_report = pipeline.screen(criteria)
    notify("Matching against CVs...")
    match_report = pipeline.match(
        profile_name=profile_name, min_llm_score=min_llm_score, on_match=on_match
    )
    notify("Drafting application emails...")
    draft_report = pipeline.draft(profile_name=profile_name, on_draft=on_draft)
    return _CycleResult(
        added=added,
        screen=screen_report,
        match=match_report,
        draft=draft_report,
    )


@app.command()
def watch(
    ctx: typer.Context,
    interval: Annotated[
        int,
        typer.Option(
            "--interval",
            "-i",
            min=5,
            help="Minutes between cycles (minimum 5). Sources also keep their own wait.",
        ),
    ] = 30,
    last: Annotated[
        bool,
        typer.Option("--last", help="Reuse answers from the previous run."),
    ] = False,
    live: Annotated[
        bool,
        typer.Option("--live", help="Actually send approved emails via SMTP."),
    ] = False,
    max_count: Annotated[
        int | None,
        typer.Option("--max", min=1, help="Maximum number of emails to send per cycle."),
    ] = None,
    cycles: Annotated[
        int,
        typer.Option("--cycles", min=0, help="Stop after N cycles (0 = until Ctrl+C)."),
    ] = 0,
) -> None:
    """Keep finding, matching and applying to jobs until you press Ctrl+C.

    Settings are read once at start-up; restart the command after changing config.yaml.
    Each cycle is skipped if another jobpilot command holds the lock.
    """
    profile_name = _get_profile(ctx)
    settings = load_settings()
    setup_logging(settings.logs_dir)

    answers = (load_last_run() or default_answers(settings)) if last else default_answers(settings)
    criteria = answers.to_criteria(settings.search.results_per_keyword)
    effective_live = live or (not settings.sending.dry_run)
    auto = settings.sending.auto_approve_min_score

    names = [source.name for source in build_sources(settings.sources)]
    console.print(
        Panel(
            f"Mode: [bold]{'LIVE' if effective_live else 'DRY-RUN'}[/bold]\n"
            f"Interval: {interval} min (plus each source's own wait)\n"
            f"Sources: {', '.join(names) or 'none configured'}\n"
            f"Daily cap: {settings.sending.daily_cap} emails in 24 h\n"
            f"Auto-approve score: {auto if auto is not None else 'off (you review drafts)'}",
            title="jobpilot watch",
            border_style="cyan",
        )
    )
    if not names:
        console.print("[red]No job sources are configured in config.yaml.[/red]")
        raise typer.Exit(code=1)
    if effective_live and auto is not None:
        console.print(f"[yellow]Emails scoring {auto}+ will be sent without your review.[/yellow]")
        if typer.prompt("Type 'yes' to allow this") != "yes":
            console.print("Not started.")
            raise typer.Exit(code=1)

    lock_path = Path("data/jobpilot.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(lock_path), timeout=0)
    app_ctx = AppContext(settings)  # built once, so the embedding model stays loaded
    pipeline = Pipeline(app_ctx)

    totals = {"cycles": 0, "added": 0, "matched": 0, "sent": 0}
    failures = 0
    try:
        while cycles == 0 or totals["cycles"] < cycles:
            totals["cycles"] += 1
            try:
                with lock:
                    result = _run_stages(
                        pipeline,
                        criteria,
                        profile_name,
                        answers.min_llm_score,
                        respect_intervals=True,
                        on_match=_show_match,
                        on_draft=_show_draft,
                    )
                    sent = pipeline.send(live=effective_live, max_count=max_count)
                    pipeline.export()
                totals["added"] += result.added
                totals["matched"] += len(result.match.matched)
                totals["sent"] += sent.sent
                failures = 0
                console.print(
                    f"[bold]Cycle {totals['cycles']}[/bold]: {result.added} new, "
                    f"{len(result.match.matched)} matched, {sent.sent} sent, "
                    f"{sent.previewed} previewed, {sent.failed} failed"
                )
            except Timeout:
                console.print(
                    f"[yellow]Cycle {totals['cycles']} skipped: another run is active.[/yellow]"
                )
            except Exception:
                failures += 1
                console.print(
                    f"[red]Cycle {totals['cycles']} failed; see data/logs/jobpilot.log. "
                    "Continuing.[/red]"
                )
                logging.getLogger("jobpilot").exception("watch cycle failed")

            if cycles and totals["cycles"] >= cycles:
                break
            # Back off after repeated failures (up to 4x), and add up to 10% jitter so
            # runs do not land on exact minutes.
            wait = interval * 60 * min(2**failures, 4) if failures else interval * 60
            wait += random.uniform(0, 0.1 * wait)
            console.print(f"Next cycle in about {int(wait // 60)} min. Press Ctrl+C to stop.")
            _sleep(wait)
    except KeyboardInterrupt:
        console.print("\nStopping watch.")

    console.print(
        Panel(
            f"Cycles: {totals['cycles']}\nNew jobs: {totals['added']}\n"
            f"Matched: {totals['matched']}\nSent: {totals['sent']}",
            title="jobpilot watch stopped",
            border_style="green",
        )
    )


def _check_llm(settings: Settings, record: Callable[[str, str, str], None]) -> None:
    """Doctor check: the AI key is set, and the provider accepts it (lists its models)."""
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
    """Doctor check: logs in to the email server once, without sending anything."""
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
