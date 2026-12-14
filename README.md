# jobpilot

A local Python CLI tool that discovers job postings accepting email applications, scores them against your CV variants, drafts tailored emails, and sends them after your approval while tracking everything in SQLite.

## How it works

One pipeline of stages around a SQLite database. Each stage reads jobs in one status and writes the next,
so any stage can run alone or resume after a crash.

```text
discover -> filter -> match -> draft -> review -> send -> export
 JobSpy,    hard      embeddings  LLM     you      SMTP    applications.xlsx
 HTML and   rules     + LLM score email   approve  (capped)
 WordPress
```

Hard rules and embeddings remove most jobs before any paid AI call. Jobs with no email can go through
`jobpilot portal` instead of `send`. `jobpilot watch` repeats the whole pipeline on a timer until you
press Ctrl+C.

## Design principles

- **Light by default:** No browser and no PyTorch in the default install; heavy dependencies load only when needed.
- **Safe by default:** Dry-run mode is on, daily send caps are enforced, jobs are never emailed twice, and applications require approval unless auto-approve is explicitly configured.
- **Pluggable & multi-profile:** Separate candidate profiles under `profiles/<name>/`, OpenAI-compatible LLM client (Gemini, Groq, OpenAI, OpenRouter, or local Ollama), and SQLite in WAL mode.

## Quickstart

Requires **Python 3.12** and **[uv](https://docs.astral.sh/uv/)**.

```bash
# 1. Install dependencies into .venv
uv sync

# 2. Initialize config.yaml, .env, profiles/default/, and data/jobpilot.db
uv run jobpilot init

# 3. Put your CV PDF(s) in profiles/default/ and update profiles/default/profile.yaml
# 4. Fill JOBPILOT_LLM__API_KEY, JOBPILOT_SMTP__USER, and JOBPILOT_SMTP__APP_PASSWORD in .env

# 5. Verify configuration, database, CV files, LLM API, and SMTP login
uv run jobpilot doctor
```

> **Note:** On Windows if `uv` is not on your `PATH`, prefix commands with `python -m uv` (e.g., `python -m uv run jobpilot doctor`).

## Usage

The quickest way is one command that asks for country, work type, keywords, days and minimum score:

```bash
uv run jobpilot run
```

Or run the pipeline stages in order (or re-run any stage on its own). Pass `--profile <name>` before any subcommand to use a different folder under `profiles/`.

```bash
# 1. Check setup, CV PDFs, LLM API, and SMTP login
uv run jobpilot doctor

# 2. Discover new postings and store unseen ones in SQLite
uv run jobpilot discover -k "web developer" -k "IT support" --country qatar --work-type any --days 7

# 3. Filter out unusable postings and score candidates against your CVs
uv run jobpilot match

# 4. Generate tailored email drafts and review each one ([a]pprove / [e]dit / [s]kip / [q]uit)
uv run jobpilot review

# 5. Preview what would be sent (dry-run by default)
uv run jobpilot send

# 6. Send approved emails live (up to --max N and within sending.daily_cap)
uv run jobpilot send --live --max 5

# Check counts per stage and filter rejection reasons
uv run jobpilot status
```

### Continuous mode (`watch`)

`watch` runs the full pipeline, waits, and repeats until you press **Ctrl+C**:

```bash
# Dry-run every 30 minutes (the default); nothing is sent
uv run jobpilot watch

# Every 15 minutes, reusing your last answers, stop after 4 cycles (good for a first test)
uv run jobpilot watch --last --interval 15 --cycles 4

# Real sending (asks you to type "yes" first if auto-approve is set)
uv run jobpilot watch --live --interval 30 --max 5
```

- Matches are listed **live**, the moment each one is found, with its score, company, CV variant,
  apply email and link. The draft line under it says whether it is waiting for your review (run
  `jobpilot review` in a second terminal) or was auto-approved. A one-line summary follows each cycle.
- `--interval` is minutes between cycles (minimum 5). Each source also keeps its own wait, set with
  `min_interval_minutes` in `config.yaml`, so LinkedIn is not hit every cycle.
- Settings are read at start-up. Restart `watch` after editing `config.yaml`.
- A cycle is skipped while another `jobpilot` command holds the lock, and a failing cycle is logged
  while the loop carries on.

## Commands

| Command | Description |
| --- | --- |
| `jobpilot init` | Creates `config.yaml`, `.env`, `profiles/default/`, and initializes `data/jobpilot.db` |
| `jobpilot doctor` | Checks config, SQLite WAL mode, profile & CV PDFs, LLM API, and SMTP login |
| `jobpilot run` | Asks the questions, then runs every stage: discover, filter, match, draft, review, send, export |
| `jobpilot run --last` | Reuses your last answers |
| `jobpilot run --yes --live` | No questions, sends auto-approved jobs; for scheduled runs (see [docs/scheduling.md](docs/scheduling.md)) |
| `jobpilot watch` | Repeats the full pipeline every `--interval` minutes (default 30) until Ctrl+C. Options: `--last`, `--live`, `--max N`, `--cycles N` (0 = forever) |
| `jobpilot discover` | Fetches and stores unseen postings (`-k/--keyword`, `--country`, `--work-type`, `--days`, `--results`) |
| `jobpilot match` | Runs hard filters, CPU embeddings, and LLM scoring against your CVs |
| `jobpilot review` | Drafts emails for matched jobs; approve, edit, skip, or quit |
| `jobpilot send` | Previews approved emails; `--live` and `--max N` send via SMTP |
| `jobpilot portal` | Optional: fills Greenhouse/Lever/other forms in a visible browser, pauses, submits on Enter |
| `jobpilot status` | Shows job counts per status and recent filter rejection reasons |
| `jobpilot export` | Rebuilds `data/applications.xlsx` and keeps your **My status** / **Notes** edits |

Add `--profile NAME` before any subcommand to work for another candidate.

## Scheduling

Two ways to run unattended:

- **`jobpilot watch`**: keeps running on its own, every `--interval` minutes, until stopped.
- **`jobpilot run --yes --live`**: one run per scheduled task (Windows Task Scheduler or cron).

Step-by-step setup for both is in [docs/scheduling.md](docs/scheduling.md). A file lock prevents
overlapping runs.

## Job sources

| Source | Configured in | Notes |
| --- | --- | --- |
| **JobSpy** (Indeed, Google Jobs, Bayt, LinkedIn) | `sources.jobspy.sites` | Only some countries. Sri Lanka and "worldwide" skip Indeed/Glassdoor automatically. LinkedIn may block you (HTTP 429) if you search too often. |
| **WordPress job sites** (e.g. jobseeker.lk) | `sources.wordpress` | Reads the site's public REST API. Gets every new post in the window; the matcher decides relevance. |
| **Custom HTML boards** (e.g. itpro.lk) | `sources.html` | CSS selectors, no code needed. Check the site's `robots.txt` first. |

Every source has `min_interval_minutes`, the minimum wait between fetches when running `watch`.

### Adding a WordPress job site

```yaml
# config.yaml
sources:
  wordpress:
    - name: jobseeker
      url: https://jobseeker.lk
      per_page: 100
      max_pages: 3
      min_interval_minutes: 30
```

### Adding an HTML job board

Boards JobSpy does not cover can be added in `config.yaml` with CSS selectors, no code needed. See the
commented `sources.html` example in [config.example.yaml](config.example.yaml).

## Portal applying (optional)

Some jobs have no email, only an application form. To handle them:

```bash
uv sync --extra portal
uv run playwright install chromium
# config.yaml: filters.allow_portal_jobs: true
uv run jobpilot discover && uv run jobpilot match
uv run jobpilot portal
```

A visible browser opens, the form is filled from your profile and CV, and the tool pauses. Check the form,
solve any CAPTCHA or login, then press Enter to submit (`s` skips, `q` quits). Greenhouse and Lever have
dedicated adapters; other forms use an LLM to map your details onto the fields. Browser sessions are saved
in `data/browser/`, so you log in once per site.

## Safety

- Dry-run is on by default; sending for real needs `--live` or `sending.dry_run: false`.
- A rolling 24-hour `daily_cap` and a random delay between emails protect your mailbox.
- A job is marked `sending` before the SMTP call, so a crash can never cause a second email.
- Nothing is sent without your approval unless `sending.auto_approve_min_score` is set.
- Drafts never state a salary figure, and the writer is told not to invent experience.
- LinkedIn is off in the example config because its User Agreement forbids automated access. Use it sparingly, and check its terms before relying on it.
- Check each site's `robots.txt` and terms before adding it as a source.
- Secrets live only in `.env`; `.env`, `profiles/` and `data/` are git-ignored.

## Project layout

```text
src/jobpilot/
  cli/         Typer commands, wizard prompts
  pipeline/    stage orchestration
  sources/     JobSpy, WordPress REST and config-driven HTML boards, plus the per-source wait timer
  processing/  email/work-type extraction, hard filters
  matching/    CV loading, embeddings, LLM scorer
  compose/     email writer and Jinja2 template
  delivery/    SMTP applier and portal adapters (Greenhouse, Lever, generic)
  export/      applications.xlsx
  infra/       database, LLM client, mailer
  core/        models, config, errors, logging
tests/         unit/ and integration/ (no network), fixtures/
docs/          scheduling guide
```

## Configuration

- **`config.yaml`**: Search defaults, job boards, filters, matching thresholds, LLM provider (`base_url`, `model`), sending limits (`dry_run`, `daily_cap`, `delay_seconds`, `auto_approve_min_score`), and export path. Copied from [config.example.yaml](config.example.yaml).
- **`.env`**: Secrets (`JOBPILOT_LLM__API_KEY`, `JOBPILOT_SMTP__USER`, `JOBPILOT_SMTP__APP_PASSWORD`). Copied from [.env.example](.env.example). Environment variables override `config.yaml`.
- **`profiles/<name>/profile.yaml`**: Candidate contact info, email signature, salary policy, and CV variant PDFs.
- **Logs**: Written to `data/logs/jobpilot.log` (5 × 1 MB rotating files).

## Troubleshooting

| Problem | Fix |
| --- | --- |
| `429` / blocked by a job board | Lower `results_per_keyword`, run less often, or drop that site from `sources.jobspy.sites`. One blocked board never stops the run. |
| Gmail `Application-specific password required` / auth error | Turn on 2-Step Verification, create a 16-character app password, put it in `JOBPILOT_SMTP__APP_PASSWORD`, then run `jobpilot doctor`. |
| Embedding model download fails or is slow | The first `match` downloads `bge-small-en-v1.5` (~130 MB) to `data/models/`. Check your connection and re-run; a partial download is retried. |
| `LLM API` fails in `doctor` | Check `JOBPILOT_LLM__API_KEY`, `llm.base_url` and `llm.model` in `config.yaml`. For Ollama use `http://localhost:11434/v1`. |
| Excel file is open and export warns | The tool wrote `applications_<timestamp>.xlsx` instead. Close Excel and export again. |
| `Another jobpilot run is already in progress` | A run holds `data/jobpilot.lock`. Wait for it, or delete the file if no run is active. |
| `watch` says "No job sources are configured" | Add a source under `sources:` in `config.yaml`, for example `jobspy.sites` or a `wordpress` entry. |
| `watch` says "not due yet" for every source | That source was fetched recently. Wait for its `min_interval_minutes`, or lower it in `config.yaml`. |
| `Invalid country_indeed` in the log | Your country is not in Indeed's list. The tool now skips Indeed and Glassdoor for that search, so this should only appear in old log lines. |
| `uv` not found on Windows | Use `python -m uv ...` or add uv to `PATH`. |
| `Playwright is not installed` | `uv sync --extra portal && uv run playwright install chromium`. |

## Database migrations

The app creates its SQLite tables on first start. For future schema changes use Alembic:

```bash
uv run alembic stamp head                              # once, on a database the app already created
uv run alembic revision --autogenerate -m "add column"  # after editing infra/tables.py
uv run alembic upgrade head
```

## Development

CI (`.github/workflows/ci.yml`) runs ruff, mypy and pytest with an 80% coverage floor on every push.

```bash
uv run ruff check src tests && uv run ruff format --check src tests
uv run mypy src
uv run pytest --cov=jobpilot
```
