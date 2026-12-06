# jobpilot

A local Python CLI tool that discovers job postings accepting email applications, scores them against your CV variants, drafts tailored emails, and sends them after your approval while tracking everything in SQLite and Excel.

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

## Configuration

- **`config.yaml`**: Search defaults, job boards, filters, matching thresholds, LLM provider (`base_url`, `model`), sending limits, and export path. Copied from [config.example.yaml](config.example.yaml).
- **`.env`**: Secrets (`JOBPILOT_LLM__API_KEY`, `JOBPILOT_SMTP__USER`, `JOBPILOT_SMTP__APP_PASSWORD`). Copied from [.env.example](.env.example). Environment variables override `config.yaml`.
- **`profiles/<name>/profile.yaml`**: Candidate contact info, email signature, salary policy, and CV variant PDFs. Use `--profile <name>` on any command to switch profiles.

## Commands

| Command | Status | Description |
| --- | --- | --- |
| `jobpilot init` | Ready | Creates `config.yaml`, `.env`, `profiles/default/`, and initializes `data/jobpilot.db` |
| `jobpilot doctor` | Ready | Checks config, SQLite WAL mode, profile & CV PDFs, LLM API, and SMTP login |
| `jobpilot discover` | Planned (Part 1) | Fetches and stores new job postings |
| `jobpilot match` | Planned (Part 3) | Screens and scores stored jobs against your CVs |
| `jobpilot review` | Planned (Part 4) | Approve, edit, or skip drafted emails |
| `jobpilot send` | Planned (Part 5) | Preview or send approved applications |
| `jobpilot status` / `export` | Planned (Part 6) | View pipeline counts and export `applications.xlsx` |
| `jobpilot run` | Planned (Part 7) | Interactive or scheduled end-to-end pipeline run |

## Development

```bash
uv run ruff check src tests
uv run mypy src
uv run pytest -v
```
