# Job Apply Automation Tool — Implementation Plan

Dec 5, 2026 · @Ishfaque Kunais

## Overview

**jobpilot** is a local Python command-line tool. It finds job postings that accept applications by email, scores each one against your CVs, drafts a tailored email, and sends it after your approval. It records every job in an Excel tracker. The plan below builds it in 9 parts. Parts 0–6 give a complete, safe tool, Part 7 adds unattended runs, and Part 8 (portal form filling) is optional.

**What you choose at each run:** country or worldwide, work type (any / remote / hybrid / onsite), keywords, how recent the posts should be, and the minimum match score.

**Design rules the code follows:**

- **Light by default.** The default install has no browser and no PyTorch. Heavy parts (Playwright, the embedding model) load only when a command needs them, so it runs on a 4 GB RAM laptop.
- **Safe by default.** Dry-run is on, there's a daily send cap, a job is never emailed twice, and nothing is sent without your approval unless you turn auto-approve on.
- **One job per module.** Each stage reads jobs from the database, does one thing, and writes back a new status. A crash loses at most the job in progress.
- **Pluggable.** A new job board, AI provider or apply method is one new class behind an existing interface. Nothing else changes.
- **Multi-profile.** Each candidate (CVs, contact details, signature) lives in its own profile folder, so the same tool can apply for more than one person.

## Tech stack

The stack is Python 3.12 managed with **uv**. Every library below was picked for being small, maintained, and good at one job. Use 3.12 rather than 3.13, because `python-jobspy` pins older numpy and pandas versions.

| Job | Library | Why this one |
| --- | --- | --- |
| Project and dependencies | uv + `pyproject.toml` | Fast installs, one lock file, reproducible setup |
| Command line | Typer | Commands and flags from type hints, help text for free |
| Terminal output | Rich | Tables, progress bars and coloured logs |
| Interactive questions | questionary | Arrow-key menus for country, work type and keywords |
| Config and validation | pydantic v2 + pydantic-settings + PyYAML | `config.yaml` and `.env` are validated at start-up, so bad config fails fast with a clear message |
| Job boards | python-jobspy | Indeed, Google Jobs, Bayt, Glassdoor and more in one call, with no browser |
| Custom boards | httpx + selectolax | Light HTTP plus a fast C-based HTML parser for boards JobSpy doesn't cover |
| Database | SQLAlchemy 2.0 on SQLite (WAL mode) | Typed models and one file on disk; switching to Postgres later is a URL change |
| CV text | pypdf | Pure Python, extracts text from your CV PDFs |
| First-pass matching | fastembed (`BAAI/bge-small-en-v1.5`) | ONNX on CPU with no PyTorch; the model is a small one-time download |
| AI scoring and writing | `openai` SDK on any OpenAI-compatible endpoint | One client for Gemini, OpenAI, OpenRouter or a local Ollama; switching provider is a config change |
| Retries | tenacity | Backoff for network calls and invalid AI JSON |
| Email templates | Jinja2 | Greeting, signature and layout stay in a file you can edit |
| Sending | `smtplib` + `email.message` (standard library) | Gmail with an app password; no extra dependency |
| Spreadsheet | openpyxl | Writes the formatted `applications.xlsx` |
| Portal forms (Part 8, optional) | Playwright | Installed only with `uv sync --extra portal` |
| Code quality | ruff, mypy, pytest | Lint and format, type checks, tests |

**Left out on purpose:**

- **sentence-transformers:** it pulls in PyTorch, about 2 GB.
- **Crawl4AI and Selenium:** they need a browser for every crawl.
- **Scrapy:** it's built for crawling thousands of pages; this tool reads a few hundred postings.
- **LangChain:** it adds layers this pipeline doesn't need.
- **A local LLM as the default:** too slow on low-spec machines. Ollama stays one config line away for people with a GPU.

## Architecture

The tool is one pipeline with 8 stages around one SQLite database. Each stage picks up jobs in one status and moves them to the next.

&#91;embedded content: jobpilot pipeline · 8 stages around one SQLite database\]

Stages 2 and 3 remove most jobs before any paid AI call. Stage 6 is the only place an application gets approved, unless you turn on auto-approve for scores above a threshold.

**Layers inside the code:**

1. **Interface** (`cli/`): parses commands and prints results. It holds no business logic.
2. **Orchestration** (`pipeline/`): runs the stages in order and reports progress.
3. **Services** (`sources/`, `processing/`, `matching/`, `compose/`, `delivery/`, `export/`): one job each, behind a small interface.
4. **Infrastructure** (`infra/`): database, AI client and SMTP. This is the only code that talks to the outside world.
5. **Core** (`core/`): models, config and errors, shared by every layer.

## Project structure

The code uses the `src/` layout and one package per layer. Folders that hold personal data (`data/`, `profiles/`, `.env`) are git-ignored.

```text
jobpilot/
├── pyproject.toml              # dependencies, extras, ruff/mypy/pytest settings, `jobpilot` command
├── config.example.yaml         # copied to config.yaml by `jobpilot init`
├── .env.example                # secrets template: SMTP app password, LLM API key
├── profiles/                   # one folder per candidate (git-ignored)
│   └── default/
│       ├── profile.yaml        # name, contact, signature, CV variants
│       └── cv_web.pdf …        # one PDF per job family
├── data/                       # runtime output (git-ignored)
│   ├── jobpilot.db             # SQLite: the source of truth
│   ├── applications.xlsx       # tracker, rebuilt from the database
│   └── logs/jobpilot.log       # rotating log file
├── src/jobpilot/
│   ├── __main__.py             # allows `python -m jobpilot`
│   ├── context.py              # AppContext: builds services lazily, once per run
│   ├── cli/
│   │   ├── app.py              # Typer commands: init, run, discover, match, review, send, status, export, doctor
│   │   ├── wizard.py           # questionary prompts → SearchCriteria
│   │   └── views.py            # Rich tables and panels
│   ├── core/
│   │   ├── models.py           # SearchCriteria, JobPosting, MatchResult, EmailDraft, enums
│   │   ├── config.py           # Settings: YAML + .env, validated
│   │   ├── errors.py           # JobpilotError and subclasses
│   │   └── logging.py          # Rich console handler + rotating file handler
│   ├── sources/
│   │   ├── base.py             # JobSource protocol
│   │   ├── jobspy_source.py    # Indeed, Google, Bayt, Glassdoor
│   │   └── html_source.py      # config-driven selectors for other boards
│   ├── processing/
│   │   ├── normalize.py        # clean text, dedupe key
│   │   ├── extract.py          # apply emails, work type
│   │   └── filters.py          # hard rules, cheapest first
│   ├── matching/
│   │   ├── resumes.py          # loads CV variants, caches their text and vectors
│   │   ├── embedder.py         # fastembed wrapper
│   │   └── scorer.py           # LLM verdict → MatchResult
│   ├── compose/
│   │   ├── writer.py           # builds EmailDraft
│   │   └── templates/application_email.j2
│   ├── delivery/
│   │   ├── base.py             # Applier protocol
│   │   ├── email_applier.py    # cap, delay, no double sends
│   │   └── portal/             # Part 8: one adapter per ATS
│   ├── infra/
│   │   ├── db.py               # engine, session factory, SQLite pragmas
│   │   ├── tables.py           # SQLAlchemy tables
│   │   ├── repository.py       # all queries live here
│   │   ├── llm.py              # OpenAI-compatible client, structured output
│   │   └── mailer.py           # SMTP session
│   ├── export/
│   │   └── excel.py            # applications.xlsx, reads your edits back
│   └── pipeline/
│       └── runner.py           # runs the stages in order
└── tests/
    ├── fixtures/               # saved postings, sample CV text
    ├── unit/                   # extract, filters, models, writer
    └── integration/            # pipeline with fake LLM and fake SMTP
```

**Dependency rule:** `cli` → `pipeline` → `sources` / `processing` / `matching` / `compose` / `delivery` / `export` → `infra` → `core`. A layer imports only from layers to its right. `core` imports nothing from the project, so the models can be tested and reused anywhere.

## Implementation plan

Build the parts in order. Each one ends with a command you can run and a clear "done when" check, and every finished part leaves a working tool. Tick the boxes as you go.

### Part 0 — Foundation

- [ ] 0.1 Create the repo with `uv init --package jobpilot`, add the `src/` layout and set up ruff, mypy and pytest in `pyproject.toml`
- [ ] 0.2 `core/models.py`: domain models and enums (`WorkType`, `JobStatus`)
- [ ] 0.3 `core/config.py`: `Settings` loaded from `config.yaml` + `.env`, with secrets as `SecretStr`
- [ ] 0.4 `core/logging.py`: Rich console output plus a rotating file at `data/logs/`
- [ ] 0.5 `infra/db.py` + `tables.py` + `repository.py`: SQLite in WAL mode, `jobs` table, unique dedupe key
- [ ] 0.6 `context.py`: `AppContext` that builds each service on first use
- [ ] 0.7 CLI commands `jobpilot init` (creates folders, config and profile templates) and `jobpilot doctor` (checks config, CV files, SMTP login, LLM key)

**Done when:** `jobpilot init && jobpilot doctor` prints a green checklist.

### Part 1 — Job discovery

- [ ] 1.1 `sources/base.py`: `JobSource` protocol
- [ ] 1.2 `sources/jobspy_source.py`: one search per keyword, maps rows to `JobPosting`, and isolates errors per keyword
- [ ] 1.3 `processing/normalize.py`: cleans whitespace and builds the dedupe key from company + title + email or URL
- [ ] 1.4 `repository.add_new()`: inserts only unseen jobs and returns the count
- [ ] 1.5 `jobpilot discover` with flags `--country`, `--work-type`, `-k/--keyword` (repeatable), `--days`

**Done when:** running `discover` twice gives the same row count; the second run adds 0 jobs.

### Part 2 — Processing and hard filters

- [ ] 2.1 `extract.find_emails()`: regex, lower-case, drops `noreply`-type addresses
- [ ] 2.2 `extract.detect_work_type()`: checks hybrid first, then remote, then onsite, otherwise `unknown`
- [ ] 2.3 `filters.py`: rules ordered cheapest first: has email → company not blacklisted → title has no excluded word → work type matches → company not applied to in the last N days
- [ ] 2.4 Rejected jobs get status `filtered_out` plus a reason, so nothing disappears silently

**Done when:** unit tests cover 20+ saved postings, and each rejection shows its reason in `jobpilot status`.

### Part 3 — Matching

- [ ] 3.1 `matching/resumes.py`: reads each CV variant with pypdf and caches the text and vector, rebuilding only when the PDF changes
- [ ] 3.2 `matching/embedder.py`: fastembed in batches of 16, with the thread count capped from config
- [ ] 3.3 Pre-score: cosine similarity against every CV variant; keeps the best score and the variant that produced it, and drops jobs under `embed_threshold`
- [ ] 3.4 `matching/scorer.py`: the LLM verdict validated as `MatchResult`, retried on invalid JSON, limited by `max_llm_calls_per_run`
- [ ] 3.5 `jobpilot match` prints a Rich table of score, title, company, CV variant and missing skills

**Done when:** a week of dry runs gives a match list you agree with; tune `embed_threshold` and `min_llm_score` until it does.

### Part 4 — Drafting and review

- [ ] 4.1 `compose/writer.py`: the LLM writes a body of at most 150 words from the job and CV; the Jinja2 template adds the greeting and signature
- [ ] 4.2 Writing rules in the prompt: no invented experience, no salary figure ("open to discussion"), and it names the role and company
- [ ] 4.3 Picks the subject line and the CV attachment from the matched variant
- [ ] 4.4 `jobpilot review`: shows each draft and lets you **a**pprove, **e**dit (opens your editor), **s**kip or **q**uit
- [ ] 4.5 Optional `auto_approve_min_score` for unattended runs (off by default)

**Done when:** every draft passes the no-salary-number check and reads well to you.

### Part 5 — Sending

- [ ] 5.1 `infra/mailer.py`: one SMTP-over-SSL login per batch, with the PDF attached
- [ ] 5.2 `delivery/email_applier.py`: daily cap over a rolling 24 hours, a random delay between sends, and status set to `sending` before each send so a crash can never cause a second email
- [ ] 5.3 Dry-run by default; real sending needs `--live` or `sending.dry_run: false`
- [ ] 5.4 `jobpilot send [--live] [--max N]`

**Done when:** a live test sends to your own second address and the job moves to `applied`.

### Part 6 — Tracking and export

- [ ] 6.1 `export/excel.py`: Applied, Matched and Rejected sheets with frozen headers, filters, status colours and clickable links
- [ ] 6.2 Two columns are yours, **My status** and **Notes**: they are read back into the database before each rebuild, so your edits survive
- [ ] 6.3 If the file is open in Excel, the tool writes `applications_<timestamp>.xlsx` and warns you instead of crashing
- [ ] 6.4 `jobpilot status` (counts per stage, today's sends) and `jobpilot export`

**Done when:** editing "My status" to "Interview", then running `export` again, keeps your edit.

### Part 7 — Full run and scheduling

- [ ] 7.1 `cli/wizard.py`: questionary prompts for country, work type, keywords, days and minimum score, saved as the last run's settings
- [ ] 7.2 `pipeline/runner.py`: discover → filter → match → draft → (review) → send → export, with a Rich progress bar per stage and a summary panel at the end
- [ ] 7.3 `jobpilot run` (asks the questions), `run --last` (reuses saved answers), `run --yes` (no questions, for scheduled runs)
- [ ] 7.4 A file lock so two runs never overlap
- [ ] 7.5 Docs for Windows Task Scheduler and cron

**Done when:** a scheduled run finishes on its own and the spreadsheet updates.

### Part 8 — Portal applying (optional)

- [ ] 8.1 `delivery/portal/base.py`: `PortalAdapter` with `can_handle(url)` and `fill(page, draft)`
- [ ] 8.2 Adapters for Greenhouse and Lever first, then a generic adapter where the LLM maps your profile to the form fields
- [ ] 8.3 Semi-automatic only: a visible browser fills the form, then pauses; you check it, solve any CAPTCHA or login, and press Enter to submit
- [ ] 8.4 Saved browser session per site, so you log in once

**Done when:** one Greenhouse and one Lever application go through with a single Enter each.

### Part 9 — Hardening

- [ ] 9.1 At least 80% test coverage on `processing`, `matching` and `delivery`
- [ ] 9.2 GitHub Actions running ruff, mypy and pytest on every push
- [ ] 9.3 README with setup in 5 commands and a troubleshooting table (429 blocks, Gmail auth, model download)
- [ ] 9.4 Alembic migrations once the schema needs its first change

## Key code

These files set the patterns the rest of the code follows. Everything is typed, every module opens with a docstring saying what it is for, and comments explain *why*, not *what*.

### core/models.py — shared data

```python
"""Domain models shared by every layer. Pure data: no I/O, no project imports."""
from __future__ import annotations

from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class WorkType(StrEnum):
    ANY = "any"          # search setting only
    REMOTE = "remote"
    HYBRID = "hybrid"
    ONSITE = "onsite"
    UNKNOWN = "unknown"  # the posting did not say


class JobStatus(StrEnum):
    NEW = "new"
    FILTERED_OUT = "filtered_out"  # failed a hard rule; the reason is stored
    SCREENED = "screened"          # passed hard rules, waiting for matching
    LOW_MATCH = "low_match"
    MATCHED = "matched"
    DRAFTED = "drafted"
    APPROVED = "approved"
    SENDING = "sending"            # set before the SMTP call; never retried automatically
    APPLIED = "applied"
    SKIPPED = "skipped"            # you chose not to apply
    FAILED = "failed"


class SearchCriteria(BaseModel):
    keywords: list[str] = Field(min_length=1)
    country: str | None = None  # None means worldwide
    work_type: WorkType = WorkType.ANY
    posted_within_days: int = Field(default=7, ge=1, le=60)
    results_per_keyword: int = Field(default=50, ge=1, le=500)

    @field_validator("work_type")
    @classmethod
    def _searchable(cls, value: WorkType) -> WorkType:
        if value is WorkType.UNKNOWN:
            raise ValueError("work_type must be any, remote, hybrid or onsite")
        return value


class JobPosting(BaseModel):
    source: str
    title: str
    company: str
    description: str
    location: str | None = None
    url: str | None = None
    emails: list[str] = Field(default_factory=list)
    date_posted: date | None = None
    work_type: WorkType = WorkType.UNKNOWN


class MatchResult(BaseModel):
    """The exact JSON the LLM must return. Validated before anything trusts it."""

    score: int = Field(ge=0, le=100)
    decision: Literal["apply", "skip"]
    matched_skills: list[str] = Field(default_factory=list, max_length=10)
    missing_skills: list[str] = Field(default_factory=list, max_length=10)
    reason: str = Field(max_length=300)


class EmailDraft(BaseModel):
    to: str
    subject: str
    body: str
    attachment: Path
```

### sources/jobspy\_source.py — job boards

```python
"""Boards covered by python-jobspy. LinkedIn is left out of the default sites:
its User Agreement forbids automated access."""
from __future__ import annotations

import logging
import math
from collections.abc import Iterator, Mapping
from datetime import date, datetime

import pandas as pd
from jobspy import scrape_jobs

from jobpilot.core.models import JobPosting, SearchCriteria, WorkType

log = logging.getLogger(__name__)


class JobSpySource:
    name = "jobspy"

    def __init__(self, sites: list[str]) -> None:
        self._sites = sites

    def fetch(self, criteria: SearchCriteria) -> Iterator[JobPosting]:
        """Yields postings one by one, so a large result never sits in memory twice."""
        place = f" in {criteria.country}" if criteria.country else ""
        for keyword in criteria.keywords:
            try:
                frame = scrape_jobs(
                    site_name=self._sites,
                    search_term=keyword,
                    google_search_term=f"{keyword} jobs{place}",  # Google Jobs reads only this field
                    location=criteria.country,
                    country_indeed=criteria.country or "worldwide",
                    is_remote=criteria.work_type is WorkType.REMOTE,
                    hours_old=criteria.posted_within_days * 24,
                    results_wanted=criteria.results_per_keyword,
                    description_format="markdown",
                )
            except Exception:  # a blocked board or bad keyword must not end the whole run
                log.exception("JobSpy failed for keyword %r", keyword)
                continue
            for row in frame.to_dict("records"):
                yield _to_posting(row)


def _text(value: object) -> str | None:
    """pandas marks empty cells as NaN; treat those and blank strings as missing."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return str(value).strip() or None


def _date(value: object) -> date | None:
    if not isinstance(value, date) or pd.isna(value):  # pd.isna also catches NaT
        return None
    return value.date() if isinstance(value, datetime) else value


def _to_posting(row: Mapping[str, object]) -> JobPosting:
    emails = _text(row.get("emails"))
    return JobPosting(
        source=f"jobspy:{_text(row.get('site')) or 'unknown'}",
        title=_text(row.get("title")) or "Untitled",
        company=_text(row.get("company")) or "Unknown company",
        description=_text(row.get("description")) or "",
        location=_text(row.get("location")),
        url=_text(row.get("job_url_direct")) or _text(row.get("job_url")),
        emails=[address.strip() for address in emails.split(",")] if emails else [],
        date_posted=_date(row.get("date_posted")),
    )
```

### processing/extract.py — emails and work type

```python
"""Pulls apply-by-email addresses and the work arrangement out of posting text."""
from __future__ import annotations

import re

from jobpilot.core.models import JobPosting, WorkType

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_NOT_FOR_CVS = ("noreply", "no-reply", "donotreply", "privacy", "unsubscribe")

# Order matters: "hybrid, 2 days remote" must read as hybrid, not remote.
_WORK_TYPE_PATTERNS = (
    (WorkType.HYBRID, re.compile(r"\bhybrid\b", re.IGNORECASE)),
    (WorkType.REMOTE, re.compile(r"\b(remote|work from home|wfh)\b", re.IGNORECASE)),
    (WorkType.ONSITE, re.compile(r"\b(on[- ]?site|in[- ]office|office[- ]based)\b", re.IGNORECASE)),
)


def find_emails(text: str) -> list[str]:
    """Unique addresses in order of appearance, minus ones that never take CVs."""
    found = (match.lower() for match in _EMAIL.findall(text))
    return list(dict.fromkeys(email for email in found if not email.startswith(_NOT_FOR_CVS)))


def detect_work_type(text: str) -> WorkType:
    return next((kind for kind, pattern in _WORK_TYPE_PATTERNS if pattern.search(text)), WorkType.UNKNOWN)


def enrich(posting: JobPosting) -> JobPosting:
    """Adds the emails found in the description and the detected work type."""
    emails = list(dict.fromkeys([*(e.lower() for e in posting.emails), *find_emails(posting.description)]))
    return posting.model_copy(update={"emails": emails, "work_type": detect_work_type(posting.description)})
```

### processing/filters.py — hard rules

```python
"""Hard rules that run before any AI call, cheapest first, so most jobs exit early."""
from __future__ import annotations

from collections.abc import Callable

from jobpilot.core.config import FilterSettings
from jobpilot.core.models import JobPosting, SearchCriteria, WorkType

Rule = Callable[[JobPosting], str | None]  # returns a rejection reason, or None to keep the job


def build_rules(cfg: FilterSettings, criteria: SearchCriteria, recently_applied: set[str]) -> list[Rule]:
    blacklist = {name.casefold() for name in cfg.company_blacklist}
    excluded_words = [word.casefold() for word in cfg.exclude_title_words]

    def has_apply_email(job: JobPosting) -> str | None:
        return None if job.emails else "no apply email"

    def company_allowed(job: JobPosting) -> str | None:
        company = job.company.casefold()
        if company in blacklist:
            return "company is blacklisted"
        if company in recently_applied:
            return f"applied to {job.company} in the last {cfg.skip_company_applied_within_days} days"
        return None

    def title_allowed(job: JobPosting) -> str | None:
        title = job.title.casefold()
        hit = next((word for word in excluded_words if word in title), None)
        return f"title contains '{hit}'" if hit else None

    def work_type_matches(job: JobPosting) -> str | None:
        if criteria.work_type == WorkType.ANY:
            return None
        actual = cfg.treat_unknown_work_type_as if job.work_type == WorkType.UNKNOWN else job.work_type
        return None if actual == criteria.work_type else f"work type is {actual}"

    return [has_apply_email, company_allowed, title_allowed, work_type_matches]


def first_rejection(job: JobPosting, rules: list[Rule]) -> str | None:
    """Stops at the first failing rule, so later rules never run for that job."""
    return next((reason for rule in rules if (reason := rule(job)) is not None), None)
```

### matching/embedder.py — fast first pass

```python
"""First-pass similarity on CPU: an ONNX model with no PyTorch, fine on 4 GB machines."""
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np
from fastembed import TextEmbedding


class Embedder:
    def __init__(self, model_name: str, cache_dir: Path, threads: int) -> None:
        self._model = TextEmbedding(model_name=model_name, cache_dir=str(cache_dir), threads=threads)

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        """One unit-length vector per text. The model truncates long texts itself."""
        vectors = np.asarray(list(self._model.embed(list(texts), batch_size=16)), dtype=np.float32)
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True).clip(min=1e-12)


def best_resume(job_vectors: np.ndarray, resume_vectors: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """For each job: the index of the closest CV variant and its cosine similarity."""
    similarity = job_vectors @ resume_vectors.T  # unit vectors, so the dot product is the cosine
    return similarity.argmax(axis=1), similarity.max(axis=1)
```

### infra/llm.py — one client for any provider

```python
"""One client for any OpenAI-compatible endpoint: Gemini, OpenAI, OpenRouter or Ollama.
Changing provider means changing base_url and model in config.yaml, nothing else."""
from __future__ import annotations

import json
from typing import TypeVar

from openai import NOT_GIVEN, OpenAI
from pydantic import BaseModel, ValidationError
from tenacity import retry, retry_if_exception_type, stop_after_attempt

from jobpilot.core.config import LLMSettings

T = TypeVar("T", bound=BaseModel)


class LLMClient:
    def __init__(self, cfg: LLMSettings) -> None:
        self._cfg = cfg
        self._client = OpenAI(
            base_url=cfg.base_url,
            api_key=cfg.api_key.get_secret_value() if cfg.api_key else "local",  # Ollama ignores the key
            timeout=cfg.timeout_seconds,
            max_retries=3,  # the SDK backs off on network errors and HTTP 429
        )

    def text(self, *, system: str, user: str) -> str:
        return self._complete(system, user, json_mode=False)

    @retry(retry=retry_if_exception_type(ValidationError), stop=stop_after_attempt(3), reraise=True)
    def structured(self, *, system: str, user: str, schema: type[T]) -> T:
        """Asks for JSON, validates it against `schema`, and retries if the model breaks the shape."""
        contract = json.dumps(schema.model_json_schema())
        raw = self._complete(f"{system}\n\nReply with JSON only, matching this schema:\n{contract}", user, json_mode=True)
        return schema.model_validate_json(raw)

    def _complete(self, system: str, user: str, *, json_mode: bool) -> str:
        response = self._client.chat.completions.create(
            model=self._cfg.model,
            temperature=self._cfg.temperature,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format={"type": "json_object"} if json_mode else NOT_GIVEN,
        )
        return response.choices[0].message.content or ""
```

### matching/scorer.py — the AI verdict

```python
"""Second-pass matching: the LLM reads the full posting and the CV variant the embedder picked."""
from __future__ import annotations

from jobpilot.core.models import JobPosting, MatchResult
from jobpilot.infra.llm import LLMClient

SYSTEM_PROMPT = """You screen job postings for one candidate.
Judge only from the CV and the posting. Never assume experience the CV does not show.
score: 0-100 fit. decision: "apply" only if the candidate meets most must-have requirements.
reason: one or two sentences."""

MAX_POSTING_CHARS = 6_000  # the tail of long postings is mostly boilerplate; this caps cost


class MatchScorer:
    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm

    def score(self, job: JobPosting, resume_text: str) -> MatchResult:
        user_prompt = (
            f"CANDIDATE CV:\n{resume_text}\n\n"
            f"JOB POSTING\nTitle: {job.title}\nCompany: {job.company}\n"
            f"Location: {job.location or 'not stated'}\n\n{job.description[:MAX_POSTING_CHARS]}"
        )
        return self._llm.structured(system=SYSTEM_PROMPT, user=user_prompt, schema=MatchResult)
```

### infra/mailer.py — SMTP

```python
"""Thin wrapper over smtplib: one SSL login per batch, CV attached as PDF."""
from __future__ import annotations

import smtplib
from collections.abc import Iterator
from contextlib import contextmanager
from email.message import EmailMessage

from jobpilot.core.config import SmtpSettings
from jobpilot.core.models import EmailDraft


class MailError(Exception):
    """A single message failed; the batch can continue."""


class SmtpSession:
    def __init__(self, server: smtplib.SMTP_SSL, sender: str) -> None:
        self._server = server
        self._sender = sender

    def send(self, draft: EmailDraft) -> None:
        message = EmailMessage()
        message["From"] = self._sender
        message["To"] = draft.to
        message["Subject"] = draft.subject
        message.set_content(draft.body)
        message.add_attachment(
            draft.attachment.read_bytes(), maintype="application", subtype="pdf", filename=draft.attachment.name
        )
        try:
            self._server.send_message(message)
        except smtplib.SMTPException as error:
            raise MailError(str(error)) from error


class Mailer:
    def __init__(self, cfg: SmtpSettings) -> None:
        self._cfg = cfg

    @contextmanager
    def session(self) -> Iterator[SmtpSession]:
        with smtplib.SMTP_SSL(self._cfg.host, self._cfg.port, timeout=30) as server:
            server.login(self._cfg.user, self._cfg.app_password.get_secret_value())
            yield SmtpSession(server, self._cfg.user)
```

### delivery/email\_applier.py — safe sending

```python
"""Sends approved drafts. Safe by design: dry-run default, rolling daily cap, no double sends."""
from __future__ import annotations

import logging
import random
import time
from dataclasses import dataclass

from jobpilot.core.config import SendingSettings
from jobpilot.core.models import JobStatus
from jobpilot.infra.mailer import Mailer, MailError
from jobpilot.infra.repository import JobRepository

log = logging.getLogger(__name__)


@dataclass
class SendReport:
    sent: int = 0
    failed: int = 0
    previewed: int = 0


class EmailApplier:
    def __init__(self, mailer: Mailer, repo: JobRepository, cfg: SendingSettings) -> None:
        self._mailer = mailer
        self._repo = repo
        self._cfg = cfg

    def send_approved(self, *, live: bool, max_count: int | None = None) -> SendReport:
        report = SendReport()
        budget = self._cfg.daily_cap - self._repo.count_applied_since(hours=24)
        if max_count is not None:
            budget = min(budget, max_count)
        if budget <= 0:
            log.warning("Daily cap of %d reached; nothing sent.", self._cfg.daily_cap)
            return report

        jobs = self._repo.list_approved(limit=budget)
        if not live:
            for job in jobs:
                log.info("[dry-run] %s | %s -> %s", job.company, job.title, job.draft.to)
            report.previewed = len(jobs)
            return report

        with self._mailer.session() as smtp:  # one login for the whole batch
            for position, job in enumerate(jobs):
                if position:  # spacing between sends keeps Gmail from flagging the account
                    time.sleep(random.uniform(*self._cfg.delay_seconds))
                self._repo.set_status(job.id, JobStatus.SENDING)  # committed first, so a crash can't resend
                try:
                    smtp.send(job.draft)
                except MailError as error:
                    self._repo.set_status(job.id, JobStatus.FAILED, error=str(error))
                    report.failed += 1
                    continue
                self._repo.mark_applied(job.id)
                report.sent += 1
        return report
```

### context.py — lazy services

```python
"""Builds each service once, on first use. A command pays only for what it touches:
`jobpilot status` never loads the embedding model or the AI client."""
from __future__ import annotations

from functools import cached_property
from typing import TYPE_CHECKING

from jobpilot.core.config import Settings
from jobpilot.infra.db import create_session_factory
from jobpilot.infra.repository import JobRepository

if TYPE_CHECKING:
    from jobpilot.delivery.email_applier import EmailApplier
    from jobpilot.infra.llm import LLMClient
    from jobpilot.matching.embedder import Embedder


class AppContext:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.repo = JobRepository(create_session_factory(settings.database_url))

    @cached_property
    def llm(self) -> LLMClient:
        from jobpilot.infra.llm import LLMClient

        return LLMClient(self.settings.llm)

    @cached_property
    def embedder(self) -> Embedder:
        from jobpilot.matching.embedder import Embedder

        cfg = self.settings.matching
        return Embedder(cfg.embed_model, cfg.model_cache_dir, cfg.threads)

    @cached_property
    def applier(self) -> EmailApplier:
        from jobpilot.delivery.email_applier import EmailApplier
        from jobpilot.infra.mailer import Mailer

        return EmailApplier(Mailer(self.settings.smtp), self.repo, self.settings.sending)
```

### pipeline/runner.py — stage pattern (first two stages)

```python
"""Runs the stages in order. Each stage reads jobs in one status and writes the next,
so any stage can run alone (`jobpilot match`) or resume after a crash."""
from __future__ import annotations

from jobpilot.context import AppContext
from jobpilot.core.models import JobStatus, SearchCriteria
from jobpilot.processing.extract import enrich
from jobpilot.processing.filters import build_rules, first_rejection
from jobpilot.sources import build_sources


class Pipeline:
    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx
        self._repo = ctx.repo

    def discover(self, criteria: SearchCriteria) -> int:
        added = 0
        for source in build_sources(self._ctx.settings.sources):
            for posting in source.fetch(criteria):
                if self._repo.add_if_new(enrich(posting)):
                    added += 1
        return added

    def screen(self, criteria: SearchCriteria) -> None:
        cfg = self._ctx.settings.filters
        recent = self._repo.companies_applied_since(days=cfg.skip_company_applied_within_days)
        rules = build_rules(cfg, criteria, recent)
        for job in self._repo.list_by_status(JobStatus.NEW):
            reason = first_rejection(job.posting, rules)
            status = JobStatus.FILTERED_OUT if reason else JobStatus.SCREENED
            self._repo.set_status(job.id, status, reason=reason)
```

The repository returns small typed records (an id plus domain models), never raw SQLAlchemy rows. That keeps database details inside `infra/`.

## Commands and configuration

One command, `jobpilot`, covers the whole workflow. Every command also takes `--profile NAME` to work for another candidate's folder.

| Command | What it does |
| --- | --- |
| `jobpilot init` | Creates `config.yaml`, `.env`, `profiles/default/` and `data/` |
| `jobpilot doctor` | Checks config, CV files, Gmail login and AI key; prints a pass/fail list |
| `jobpilot run` | Asks the questions, then runs every stage up to review |
| `jobpilot run --last` | Reuses your last answers |
| `jobpilot run --yes --live` | No questions, sends auto-approved jobs; for scheduled runs |
| `jobpilot discover -k "web developer" -k CRM --country qatar --work-type hybrid --days 7` | Fetches and stores new jobs only |
| `jobpilot match` | Screens and scores stored jobs; prints the ranked table |
| `jobpilot review` | Approve, edit or skip each draft |
| `jobpilot send` | Preview of what would go out |
| `jobpilot send --live --max 10` | Sends up to 10 approved applications |
| `jobpilot status` | Counts per stage, today's sends, recent failures |
| `jobpilot export` | Rebuilds `applications.xlsx` |

**Setup in 5 steps:**

```bash
git clone <repo> jobpilot && cd jobpilot
uv sync                       # installs Python 3.12 deps into .venv
uv run jobpilot init          # creates config, .env and folders
# put your CV PDFs in profiles/default/, fill .env and profile.yaml
uv run jobpilot doctor        # everything should be green before the first run
```

### config.example.yaml

```yaml
search:                         # defaults for the questions; `run --last` reuses your last answers
  keywords: [web developer, digital marketing]
  country: qatar                # null = worldwide
  work_type: any                # any | remote | hybrid | onsite
  posted_within_days: 7
  results_per_keyword: 50

sources:
  jobspy:
    sites: [indeed, google, bayt]   # linkedin left out on purpose (User Agreement)

filters:
  company_blacklist: []
  exclude_title_words: [intern, driver, nurse]
  treat_unknown_work_type_as: onsite
  skip_company_applied_within_days: 30

matching:
  embed_model: BAAI/bge-small-en-v1.5
  threads: 2                    # keep low on small machines
  embed_threshold: 0.55         # tune after a week of dry runs
  min_llm_score: 70
  max_llm_calls_per_run: 40     # caps cost and run time

llm:                            # any OpenAI-compatible endpoint
  base_url: https://generativelanguage.googleapis.com/v1beta/openai/
  model: gemini-2.5-flash       # check the provider's current model name
  temperature: 0.2
  timeout_seconds: 60
  # Local alternative: base_url http://localhost:11434/v1, model qwen2.5:7b

sending:
  dry_run: true                 # real sending needs --live or false here
  require_review: true
  auto_approve_min_score: null  # e.g. 85 for unattended runs
  daily_cap: 15
  delay_seconds: [90, 240]      # random gap between emails

export:
  xlsx_path: data/applications.xlsx
```

### .env.example (never committed)

```bash
JOBPILOT_LLM__API_KEY=
JOBPILOT_SMTP__USER=you@gmail.com
JOBPILOT_SMTP__APP_PASSWORD=    # 16-character Gmail app password, needs 2-Step Verification
```

### profiles/default/profile.yaml

```yaml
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
```

### applications.xlsx columns

| Job ID | Date found | Date applied | Company | Job title | Location | Work type | Source | Match score | Missing skills | CV used | Sent to | Job link | Status | My status | Notes |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |

The tool fills every column except **My status** and **Notes**, which are yours. Your edits there are read back before each rebuild.

## Performance, quality and scaling

### Running well on low-spec computers

- **No browser and no PyTorch** in the default install; Playwright is an optional extra used only in Part 8.
- **Lazy loading:** `AppContext` builds the AI client, the embedder and the mailer only when a command needs them, so `status`, `review` and `export` start almost instantly.
- **Each job is processed once:** the dedupe key stops repeats at insert time, and CV vectors are cached and rebuilt only when a PDF changes.
- **The cheap filter decides the expensive one:** hard rules and embeddings remove most jobs before any AI call, and `max_llm_calls_per_run` caps the rest.
- **Streaming, not loading:** sources yield postings one by one, the database writes in batches of 50, and embeddings run in batches of 16 on `threads: 2`.
- **SQLite in WAL mode** with an index on `status`, so reads stay fast while a run writes.
- **Network-bound work stays simple:** stages run one after another and the slow part is waiting on websites. Sequential code with timeouts uses less memory than async on small machines.

### Best practices built in

- **Typing everywhere:** `mypy --strict` on `src/`, and Pydantic validation at every boundary (config, scraped data, AI output).
- **Secrets** only in `.env`, read as `SecretStr`, never logged; `.env`, `profiles/` and `data/` are in `.gitignore`.
- **Errors stay contained:** one bad job or board is logged with its reason and the run continues; `doctor` catches setup problems before a run.
- **Logging:** Rich console output for you, plus a rotating file (`data/logs/`, 5 × 1 MB) for debugging.
- **Polite scraping:** delays between boards, results capped per keyword, LinkedIn off by default.
- **Privacy:** CVs stay on your computer. Only CV text and job text go to the AI provider you configure, and Ollama keeps even that local.
- **Formatting and lint:** `ruff format` and `ruff check` on save and in CI.

### Testing

| Layer | How it's tested |
| --- | --- |
| `processing` | Unit tests on 20+ saved real postings: emails found, work type, every filter reason |
| `matching` | A fake `LLMClient` returning fixed JSON; a malformed-JSON case checks the retry |
| `delivery` | A fake SMTP session: daily cap, dry-run, and a crash after `sending` never resends |
| `export` | Write, edit "My status", rebuild; the edit survives |
| Pipeline | One integration test from saved postings to an `applied` row, with no network |

### Scaling path

Each step below needs only additions; existing code stays as it is.

1. **More boards:** add a class that implements `JobSource` and list it in `config.yaml`.
2. **More apply methods:** add a `PortalAdapter` per system (Greenhouse, Lever, Workday) under `delivery/portal/`.
3. **More candidates:** add a folder under `profiles/`, and each run picks one with `--profile`.
4. **More data:** change `database_url` to Postgres; the SQLAlchemy models and Alembic migrations carry over.
5. **More throughput:** run the scoring step with a small thread pool (2–4 workers), or move stages onto a task queue if it ever runs as a server.
