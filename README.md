# jobpilot

A local, privacy-first job-search assistant with a **browser UI** and **CLI**. It discovers job postings accepting email applications, scores them against your CV PDFs (embeddings + LLM), drafts tailored emails, and sends them only after your approval while tracking everything in SQLite and Excel.

- **Local-only:** Your CVs, email credentials, and job database stay on your own PC (`127.0.0.1`).
- **Safe by default:** Practice mode (dry-run) is on by default, daily send caps are enforced, jobs are never emailed twice, and drafts require your approval unless auto-approve is explicitly enabled.
- **Light by default:** Heavy optional extras (`ui` for the web dashboard, `portal` for Playwright browser forms) only install when you ask for them.

---

## Table of Contents

- [Quickstart (Windows — Local Web UI)](#quickstart-windows--local-web-ui)
- [Quickstart (From Source / CLI)](#quickstart-from-source--cli)
- [Web UI Overview](#web-ui-overview)
- [CLI Usage](#cli-usage)
- [Commands](#commands)
- [Job Sources](#job-sources)
- [Portal Applying (Optional)](#portal-applying-optional)
- [Safety & Security](#safety--security)
- [Configuration](#configuration)
- [Project Layout](#project-layout)
- [Troubleshooting](#troubleshooting)
- [Development & Migrations](#development--migrations)

---

## Quickstart (Windows — Local Web UI)

No Python or administrator rights required. Open **PowerShell** and run:

```powershell
irm https://raw.githubusercontent.com/Rahfath/jobpilot/master/install.ps1 | iex
```

What this does:
1. Installs **[uv](https://docs.astral.sh/uv/)** if missing (uv downloads Python 3.12 automatically).
2. Installs `jobpilot[ui]` and creates **Desktop** and **Start Menu** shortcuts.
3. Launches `http://127.0.0.1:<port>` in your browser, starting with the **Setup Wizard**.

Later runs: double-click the **jobpilot** shortcut or run `jobpilot ui` in PowerShell.

> **Security note:** `irm ... | iex` executes a remote script in memory. If you prefer to inspect it first:
> ```powershell
> irm https://raw.githubusercontent.com/Rahfath/jobpilot/master/install.ps1 -OutFile install.ps1
> notepad install.ps1
> .\install.ps1
> ```

---

## Quickstart (From Source / CLI)

Requires **Python 3.12** and **[uv](https://docs.astral.sh/uv/)**.

```bash
# Clone and install (include --extra ui for the local web dashboard)
git clone https://github.com/Rahfath/jobpilot.git
cd jobpilot
uv sync --extra ui
```

### Launch the Web UI using your repo folder

By default, `jobpilot ui` stores data in `%LOCALAPPDATA%\jobpilot` (so shortcuts work from anywhere). To point it at your cloned repo folder instead:

```powershell
$env:JOBPILOT_HOME = (Get-Location).Path
uv run jobpilot ui
```

### Or initialize and use the CLI

```bash
uv run jobpilot init      # creates config.yaml, .env, profiles/default/, data/jobpilot.db
# Add CV PDF(s) to profiles/default/ and update profiles/default/profile.yaml
# Fill JOBPILOT_LLM__API_KEY, JOBPILOT_SMTP__USER, and JOBPILOT_SMTP__APP_PASSWORD in .env
uv run jobpilot doctor    # verify config, database, CV files, LLM API, and SMTP login
```

> **Windows note:** If `uv` is not on your `PATH`, prefix commands with `python -m uv` (e.g., `python -m uv run jobpilot doctor`).

---

## Web UI Overview

- **Setup Wizard (`/setup`)**: Guided first-run setup for your name, signature, PDF CV upload, Gmail App Password (**Test login**), AI key (**Test AI key**), job preferences, and job sites.
- **Dashboard (`/`)**: Big **Start / Stop monitoring** button, active job sources, counts (*Found*, *Matched*, *Waiting for your approval*, *Approved to send*, *Sent today*), and a **live activity feed**.
- **Jobs (`/jobs`)**: Tabs for *Waiting for your approval*, *Approved*, *Sent*, and *Not a match*. Review match score, matched/missing skills, edit the drafted email inline, **Approve**, **Skip**, or **Send approved now**.
- **History (`/history`)**: Sent applications with editable **My status** and **Notes**, plus a one-click **Download Excel** (`applications.xlsx`).
- **Settings (`/settings`)**: Update profile, CVs, preferences, JobSpy & WordPress job sites, credentials (secrets are masked and written only to `.env`), and sending limits (turning off Practice mode requires confirmation).
- **Health check (`/health`)**: Visual green/yellow/red diagnostics with plain-language fixes.

---

## How the Pipeline Works

One pipeline of stages around a SQLite database. Each stage reads jobs in one status and writes the next, so any stage can run alone or resume after a crash:

```text
discover -> filter -> match -> draft -> review -> send -> export
 JobSpy,    hard      embeddings  LLM     you      SMTP    applications.xlsx
 HTML &     rules     + LLM score email   approve  (capped)
 WordPress
```

Hard rules and local CPU embeddings (`BAAI/bge-small-en-v1.5`) remove most irrelevant jobs before any paid AI call. Jobs with no apply email can go through `jobpilot portal` instead of `send`.

---

## CLI Usage

Run the full interactive pipeline in one command:

```bash
uv run jobpilot run
```

Or run individual stages (pass `--profile <name>` before any subcommand to use another profile under `profiles/`):

```bash
uv run jobpilot doctor
uv run jobpilot discover -k "web developer" -k "IT support" --country qatar --work-type any --days 7
uv run jobpilot match
uv run jobpilot review
uv run jobpilot send              # dry-run preview by default
uv run jobpilot send --live --max 5
uv run jobpilot status
```

### Continuous Mode (`watch`) & Scheduling

`watch` repeats the full pipeline on a timer until **Ctrl+C**:

```bash
uv run jobpilot watch                                  # dry-run every 30 min
uv run jobpilot watch --last --interval 15 --cycles 4  # reuse last answers, 4 cycles
uv run jobpilot watch --live --interval 30 --max 5     # live sending (prompts if auto-approve is on)
```

- Matches appear **live** as they are found, followed by a one-line cycle summary.
- `--interval` sets minutes between cycles (minimum 5); each source also honors its own `min_interval_minutes`.
- A file lock (`data/jobpilot.lock`) prevents overlapping runs across CLI and UI.
- For Windows Task Scheduler / cron setup with `jobpilot run --yes --live`, see [docs/scheduling.md](docs/scheduling.md).

---

## Commands

| Command | Description |
| --- | --- |
| `jobpilot ui` | Opens the local web UI in your browser (`uv sync --extra ui` required) |
| `jobpilot init` | Creates `config.yaml`, `.env`, `profiles/default/`, and initializes `data/jobpilot.db` |
| `jobpilot doctor` | Checks config, SQLite WAL mode, profile & CV PDFs, LLM API, and SMTP login |
| `jobpilot run` | Interactive prompt + full pipeline (`discover` -> `export`) |
| `jobpilot run --last` | Reuses your last answers |
| `jobpilot run --yes --live` | Non-interactive live run for scheduled tasks |
| `jobpilot watch` | Repeats the pipeline every `--interval` min (`--last`, `--live`, `--max N`, `--cycles N`) |
| `jobpilot discover` | Fetches and stores unseen postings (`-k`, `--country`, `--work-type`, `--days`, `--results`) |
| `jobpilot match` | Runs hard filters, CPU embeddings, and LLM scoring against your CVs |
| `jobpilot review` | Drafts emails for matched jobs; approve, edit, skip, or quit |
| `jobpilot send` | Previews approved emails; `--live` and `--max N` send via SMTP |
| `jobpilot portal` | Optional: fills Greenhouse/Lever/other forms in a visible browser (`--extra portal`) |
| `jobpilot status` | Shows job counts per status and recent filter rejection reasons |
| `jobpilot export` | Rebuilds `data/applications.xlsx` and syncs your **My status** / **Notes** edits |

---

## Job Sources

| Source | Configured in | Notes |
| --- | --- | --- |
| **JobSpy** (`indeed`, `google`, `bayt`, `linkedin`, `glassdoor`, `zip_recruiter`) | `sources.jobspy.sites` | Country support varies; Sri Lanka and "worldwide" skip Indeed/Glassdoor automatically. LinkedIn may rate-limit (`429`) if queried too often. |
| **WordPress job sites** (e.g., `jobseeker.lk`) | `sources.wordpress` | Reads the site's public REST API (`/wp-json/wp/v2/posts`). Configurable in `config.yaml` or **Settings**. |
| **Custom HTML boards** (e.g., `itpro.lk`) | `sources.html` | CSS selectors in `config.yaml`, no code needed. Check `robots.txt` first. |

### Adding a WordPress Job Site

```yaml
# config.yaml (or add directly in the Web UI under Settings)
sources:
  wordpress:
    - name: jobseeker
      url: https://jobseeker.lk
      per_page: 100
      max_pages: 3
      min_interval_minutes: 30
```

For custom HTML boards, see the commented `sources.html` example in [config.example.yaml](config.example.yaml).

---

## Portal Applying (Optional)

For matched postings without an email address:

```bash
uv sync --extra portal
uv run playwright install chromium
# config.yaml: filters.allow_portal_jobs: true
uv run jobpilot discover && uv run jobpilot match
uv run jobpilot portal
```

A visible browser opens, fills the form from your profile and CV, and pauses so you can inspect it, solve any CAPTCHA/login, and press Enter to submit (`s` skips, `q` quits). Browser sessions are stored in `data/browser/`.

---

## Safety & Security

- **Dry-run by default:** Real sending requires `--live` (CLI) or turning off Practice mode with confirmation (Web UI).
- **Rate limits & idempotency:** Rolling 24-hour `daily_cap`, random delay between sends, and a `sending` state guard prevent duplicate emails.
- **No fabricated claims:** Drafts never state a salary figure, and prompts instruct the LLM not to invent experience.
- **Local web protection:** The UI binds to `127.0.0.1` only, validates `Host`/`Origin` headers and a per-session CSRF token on every `POST`, restricts uploads to valid PDFs, masks secrets, and writes secrets only to `.env`.
- **Git hygiene:** `.env`, `config.yaml`, `profiles/`, and `data/` are git-ignored.

---

## Configuration

- **`config.yaml`**: Search defaults, job sources, filters, matching thresholds, LLM provider (`base_url`, `model`), sending limits, and export path (template: [config.example.yaml](config.example.yaml)).
- **`.env`**: Secrets (`JOBPILOT_LLM__API_KEY`, `JOBPILOT_SMTP__USER`, `JOBPILOT_SMTP__APP_PASSWORD`) (template: [.env.example](.env.example)).
- **`profiles/<name>/profile.yaml`**: Candidate details, email signature, salary policy, and CV variant PDFs.
- **Logs**: `data/logs/jobpilot.log` (5 × 1 MB rotating files).

---

## Project Layout

```text
src/jobpilot/
  cli/         Typer CLI commands and interactive prompts
  ui/          FastAPI + Jinja2 + vendored htmx local web UI and background worker
  pipeline/    Stage orchestration, shared cycle runner, and review service
  sources/     JobSpy, WordPress REST API, HTML boards, and per-source cooldown state
  processing/  Email/work-type extraction and hard filters
  matching/    PDF CV loading, CPU embeddings, and LLM scorer
  compose/     Email writer and Jinja2 templates
  delivery/    SMTP applier and Playwright portal adapters
  export/      Excel tracker (applications.xlsx)
  infra/       SQLite/SQLAlchemy repository, LLM client, and mailer
  core/        Models, config, atomic settings store, diagnostics, errors, logging
tests/         Unit and integration tests (no network) + fixtures
docs/          Scheduling guide and UI architecture plan
install.ps1    Windows one-line installer
```

---

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `429` / blocked by a job board | Lower `results_per_keyword`, increase `min_interval_minutes`, or disable that board. One blocked board never stops a cycle. |
| Gmail `Application-specific password required` / auth error | Enable 2-Step Verification, create a 16-character App Password, save it in `.env` or **Settings**, and test with `doctor` / **Test login**. |
| First match download is slow or fails | The first `match` downloads `BAAI/bge-small-en-v1.5` (~130 MB) to `data/models/`. Re-run if interrupted. |
| `LLM API` fails in `doctor` | Verify `JOBPILOT_LLM__API_KEY`, `llm.base_url`, and `llm.model`. For local Ollama, use `http://localhost:11434/v1`. |
| UI shows empty config when you already configured the repo | Run `$env:JOBPILOT_HOME = (Get-Location).Path` before `uv run jobpilot ui`. |
| `Another jobpilot run is already in progress` | Another CLI/UI cycle holds `data/jobpilot.lock`. Wait for it to finish, or remove the stale lock if no run is active. |
| Excel file is open during export | `jobpilot` writes `applications_<timestamp>.xlsx` instead. Close Excel and export again. |
| `Playwright is not installed` | Run `uv sync --extra portal && uv run playwright install chromium`. |

---

## Development & Migrations

CI (`.github/workflows/ci.yml`) runs `ruff`, `mypy`, and `pytest` with an 80% coverage floor on every push:

```bash
uv sync --extra ui
uv run ruff check src tests && uv run ruff format --check src tests
uv run mypy src
uv run pytest --cov=jobpilot --cov-fail-under=80
```

For database schema changes with Alembic:

```bash
uv run alembic stamp head                              # once, on an existing DB
uv run alembic revision --autogenerate -m "add column"  # after editing infra/tables.py
uv run alembic upgrade head
```
