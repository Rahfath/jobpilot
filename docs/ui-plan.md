# Plan: a simple local UI, started with one PowerShell command (like WinUtil)

## Context

The tool is a CLI. The user wants a UI that **non-technical people** can use, started the way Chris
Titus's WinUtil is: open PowerShell, paste one line, and a tool appears. Decided with the user: it
runs **on each person's own computer** (their CV, email password and job data never leave their PC),
not as a shared website.

**How WinUtil works** (checked): `irm christitus.com/win | iex` downloads a single PowerShell script
and runs it in memory (`irm` = download, `iex` = run). The script builds a Windows (WPF) window. Our
core is Python, so we copy the *start-up idea*, not the window technology: a one-line PowerShell
command that installs what is missing and opens a local web page. WinUtil needs administrator rights;
ours should **not**.

The repo `Rahfath/jobpilot` is public (unauthenticated GitHub API and raw file requests return 200),
so a raw-GitHub one-liner works. No web libraries are installed yet (`jinja2` already is).

## What the user will do

```powershell
irm https://raw.githubusercontent.com/Rahfath/jobpilot/master/install.ps1 | iex
```

1. The script installs **uv** if missing (official installer, no admin), then installs jobpilot with
   `uv tool install`; uv downloads Python 3.12 itself, so nothing else is needed.
2. It starts `jobpilot ui`, which opens the browser at `http://127.0.0.1:<port>`.
3. First run shows a **setup wizard**; after that it opens on the dashboard.
Later runs: just `jobpilot ui` (the script also creates a Start-menu/desktop shortcut for it).

## Screens (plain language, no jargon)

1. **Setup wizard**: your name and signature; upload CV PDF(s); Gmail address + app password with
   step-by-step help and a "Test login" button; AI provider key with a "Test" button; job preferences
   (country, keywords, remote/hybrid/onsite, how recent, minimum match score); which job sites to use.
2. **Dashboard**: big Start / Stop monitoring button, status, counts ("Found 40, Matched 3, Waiting
   for your approval 2, Sent today 1 of 15"), and a **live feed** of matches as they are found.
3. **Jobs**: tabs Waiting for approval, Approved, Sent, Not a match. Each draft shows the email,
   score, why it matched, missing skills; buttons **Approve, Edit, Skip**; "Send approved now".
4. **Settings**: the same fields as the wizard, plus sending limits; secrets are never shown back.
5. **History**: sent applications with editable "My status" and "Notes", and an Excel download.
6. **Health check**: the `doctor` checklist as green/red items with plain-language fixes.

Safety defaults the UI must keep: **practice mode (dry-run) is on** until the user turns on real
sending; switching it on needs a confirm dialog; the daily cap is shown prominently.

## Architecture (reuse what exists)

- **New optional extra** `ui = [fastapi, uvicorn, python-multipart]` in `pyproject.toml`, so the
  default install stays light. **FastAPI + Jinja2 templates + htmx** (a ~15 KB file vendored under
  `static/`, so no CDN and it works offline). No JavaScript build step, no Node.
- **`src/jobpilot/ui/`**: `server.py` (app factory, runs on 127.0.0.1 only, free port),
  `routes_*.py` (pages and htmx fragments), `templates/`, `static/`, `worker.py`.
- **`worker.py`**: runs the watch loop on a background thread with start/stop events. Reuses
  `_run_stages`, `Pipeline`, `SourceState`, the `data/jobpilot.lock` file and the `on_match` /
  `on_draft` callbacks just added in `pipeline/runner.py`; those callbacks feed an in-memory event
  list that the dashboard streams with Server-Sent Events.
- **Move shared logic out of `cli/app.py`** so CLI and UI both call it: the doctor checks into
  `core/diagnostics.py` (returns a list of results, not printed text); `_run_stages` and the cycle
  into `pipeline/cycle.py`; review actions (approve, edit, skip) into a small service using the
  existing `JobRepository.set_status` and `update_draft`.
- **Settings store** `core/settings_store.py`: validates with the existing `Settings` model, writes
  `config.yaml` atomically, writes secrets only to `.env`, and never returns secrets to the page.
- **App home folder**: today paths are relative to the current folder. `jobpilot ui` switches to a
  per-user folder (`%LOCALAPPDATA%\jobpilot`, overridable with `JOBPILOT_HOME`) before loading
  settings, so `data/`, `profiles/` and `config.yaml` live in one predictable place.
- **Local-web security**: bind to 127.0.0.1; check the `Origin`/`Host` header and a per-session token
  on every POST (stops other websites in the browser from calling localhost); secrets masked;
  uploads limited to PDFs and stored under `profiles/`.
- **`install.ps1`** at the repo root: no admin; prints what it will do; installs uv if missing; runs
  `uv tool install "jobpilot[ui] @ git+https://github.com/Rahfath/jobpilot.git"` (pin a release tag
  once releases exist); creates the shortcut; launches `jobpilot ui`. Documented caution that
  `irm | iex` runs remote code, so users can download and read `install.ps1` first.

## Phases

1. **Core UI**: `jobpilot ui`, dashboard, Start/Stop worker, live feed, Jobs review (approve, edit,
   skip), history and Excel download; refactor shared code out of the CLI.
2. **Setup wizard and settings**: CV upload, email and AI "Test" buttons, preferences, sources,
   safety toggles; health-check page.
3. **One-line installer**: `install.ps1`, shortcut, README section, tested on a fresh Windows user.
4. **Later, optional**: native window (pywebview), single `.exe`, macOS/Linux installer.

## Honest limits

- The user still needs a Gmail app password and an AI key (the UI explains how, but it can't create
  them). The first match downloads a ~130 MB model. Scraping blocks (LinkedIn 429) can't be hidden by
  a UI. Auto-sending stays opt-in because wrong emails hurt the sender.

## Tests

- FastAPI `TestClient` tests: each page loads; approve/edit/skip change job status; settings save
  writes secrets only to `.env` and masks them; POST without the session token or from a foreign
  Origin is rejected; worker start/stop with a fake pipeline; SSE event stream; CV upload rejects
  non-PDF files.
- Unit tests for `settings_store` (round trip, atomic write) and `diagnostics`; existing CLI tests
  (`test_cli_part0.py`, `test_run_cli.py`, `test_watch_cli.py`) must still pass after the refactor.
- Keep coverage at or above 80% and `ruff`, `mypy` clean.

## Verification

1. `uv sync --extra ui`, then `uv run jobpilot ui`; walk the wizard in the browser, upload a CV, test
   the email and AI buttons, start monitoring in practice mode, and watch a match appear live.
2. Approve a draft in the UI, then confirm `uv run jobpilot status` shows it as approved.
3. Run `install.ps1` on a clean Windows user account (or a VM) with no uv or Python installed.
4. `uv run pytest --cov=jobpilot --cov-fail-under=80`, `uv run ruff check src tests`,
   `uv run mypy src`.
