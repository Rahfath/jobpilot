# jobpilot

A local Python CLI tool that discovers job postings accepting email applications, scores them against your CV variants, drafts tailored emails, and sends them after your approval while tracking everything in SQLite.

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

Run the pipeline stages in order (or re-run any stage on its own). Pass `--profile <name>` before any subcommand to use a different folder under `profiles/`.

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

## Commands

| Command | Status | Description |
| --- | --- | --- |
| `jobpilot init` | Ready | Creates `config.yaml`, `.env`, `profiles/default/`, and initializes `data/jobpilot.db` |
| `jobpilot doctor` | Ready | Checks config, SQLite WAL mode, profile & CV PDFs, LLM API, and SMTP login |
| `jobpilot discover` | Ready | Fetches and stores unseen job postings (`-k/--keyword`, `--country`, `--work-type`, `--days`, `--results`) |
| `jobpilot match` | Ready | Runs hard filters, CPU embeddings, and LLM scoring against your CVs |
| `jobpilot review` | Ready | Drafts emails for matched jobs and lets you approve, edit, skip, or quit |
| `jobpilot send` | Ready | Previews approved emails by default; use `--live` and `--max N` to send via SMTP |
| `jobpilot status` | Ready | Shows job counts per status and recent filter rejection reasons |
| `jobpilot export` | Planned (Part 6) | Exports and syncs `data/applications.xlsx` |
| `jobpilot run` | Planned (Part 7) | Interactive or scheduled end-to-end pipeline run |

## Configuration

- **`config.yaml`**: Search defaults, job boards, filters, matching thresholds, LLM provider (`base_url`, `model`), sending limits (`dry_run`, `daily_cap`, `delay_seconds`, `auto_approve_min_score`), and export path. Copied from [config.example.yaml](config.example.yaml).
- **`.env`**: Secrets (`JOBPILOT_LLM__API_KEY`, `JOBPILOT_SMTP__USER`, `JOBPILOT_SMTP__APP_PASSWORD`). Copied from [.env.example](.env.example). Environment variables override `config.yaml`.
- **`profiles/<name>/profile.yaml`**: Candidate contact info, email signature, salary policy, and CV variant PDFs.
- **Logs**: Written to `data/logs/jobpilot.log` (5 × 1 MB rotating files).

## Development

```bash
uv run ruff check src tests
uv run mypy src
uv run pytest -v
```
