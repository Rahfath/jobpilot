"""Application configuration loaded from config.yaml and .env, with secrets masked."""

from __future__ import annotations

from contextvars import ContextVar
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, SecretStr, ValidationError
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    YamlConfigSettingsSource,
)

from jobpilot.core.errors import ConfigError, ProfileError
from jobpilot.core.models import CandidateProfile, JobLevel, JobType, WorkType

# Lets load_settings() pass a custom config path into Settings without changing its signature.
_CONFIG_PATH: ContextVar[Path] = ContextVar("_CONFIG_PATH", default=Path("config.yaml"))


# --- Settings sections. Each class mirrors one section of config.yaml. ---


class SearchSettings(BaseModel):
    """Default search options; the run wizard can override them."""

    keywords: list[str] = Field(default_factory=lambda: ["web developer", "digital marketing"])
    country: str | None = None  # None means worldwide
    city: str = ""  # optional, narrows the place searched, e.g. "Colombo"
    my_experience_years: int | None = Field(default=None, ge=0, le=60)  # skip jobs asking far more
    min_salary_monthly: int | None = Field(default=None, ge=0)  # skip jobs that pay clearly less
    salary_currency: str = ""  # currency of min_salary_monthly, e.g. "LKR"; salary rule needs it
    job_levels: list[JobLevel] = Field(default_factory=list)  # e.g. [junior, mid]; empty = any
    job_types: list[JobType] = Field(default_factory=list)  # e.g. [full_time]; empty = any
    use_cv_keywords: bool = True  # also search for the job titles found in your CV
    work_type: WorkType = WorkType.ANY
    posted_within_days: int = Field(default=7, ge=1, le=60)
    results_per_keyword: int = Field(default=50, ge=1, le=500)


class JobSpySettings(BaseModel):
    """Which built-in job boards JobSpy searches."""

    sites: list[str] = Field(default_factory=lambda: ["indeed", "google", "bayt"])
    min_interval_minutes: int = Field(default=180, ge=0)  # `watch` waits this long between fetches


class WordPressBoardSettings(BaseModel):
    """A WordPress job site read through its public REST API (`/wp-json/wp/v2/posts`)."""

    name: str
    url: str  # site root, e.g. https://jobseeker.lk
    per_page: int = Field(default=100, ge=1, le=100)
    max_pages: int = Field(default=3, ge=1)  # caps requests per fetch
    min_interval_minutes: int = Field(default=30, ge=0)  # `watch` waits this long between fetches


class HtmlBoardSettings(BaseModel):
    """One config-driven HTML job board: a search URL plus CSS selectors."""

    name: str
    url: str  # may contain {keyword} and {country}
    item: str  # CSS selector for one posting card
    title: str  # selectors below are relative to the card
    company: str | None = None
    location: str | None = None
    link: str | None = None  # element whose href is the posting URL
    description: str | None = None
    base_url: str | None = None  # used to resolve relative links
    delay_seconds: float = Field(default=2.0, ge=0.0)
    fetch_details: bool = False  # open each posting page to read the full description
    min_interval_minutes: int = Field(default=120, ge=0)  # `watch` waits this long between fetches


class SourcesSettings(BaseModel):
    """All job sources: the built-in JobSpy boards plus any custom HTML boards."""

    jobspy: JobSpySettings = Field(default_factory=JobSpySettings)
    html: list[HtmlBoardSettings] = Field(default_factory=list)
    wordpress: list[WordPressBoardSettings] = Field(default_factory=list)


class FilterSettings(BaseModel):
    """Rules for the cheap hard filters that run before any AI call."""

    allow_portal_jobs: bool = False  # keep postings with no email if they sit on a known ATS
    company_blacklist: list[str] = Field(default_factory=list)
    exclude_title_words: list[str] = Field(default_factory=lambda: ["intern", "driver", "nurse"])
    treat_unknown_work_type_as: WorkType = WorkType.ONSITE
    skip_company_applied_within_days: int = Field(default=30, ge=0)
    must_mention_words: list[str] = Field(default_factory=list)  # job must contain one of these
    require_relevance: bool = True  # skip jobs unrelated to your keywords and CV skills
    min_skill_hits: int = Field(default=1, ge=1)  # CV skills a job must mention to count
    experience_tolerance_years: int = Field(default=1, ge=0)  # extra years asked that are still OK


class MatchingSettings(BaseModel):
    """Settings for the two-step matcher (fast embedding check, then AI scoring)."""

    embed_model: str = "BAAI/bge-small-en-v1.5"  # small model, runs on CPU
    model_cache_dir: Path = Path("data/models")  # where the model is stored once downloaded
    threads: int = Field(default=2, ge=1)  # CPU threads used by the embedding model
    embed_threshold: float = Field(default=0.55, ge=0.0, le=1.0)  # minimum first-pass similarity
    min_llm_score: int = Field(default=70, ge=0, le=100)  # minimum AI score to draft an email
    max_llm_calls_per_run: int = Field(default=40, ge=1)  # cap on paid AI calls per run


class LLMSettings(BaseModel):
    """Connection to the AI provider. Any OpenAI-compatible service works."""

    base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    model: str = "gemini-2.5-flash"
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    timeout_seconds: int = Field(default=60, ge=1)
    api_key: SecretStr | None = None


class SmtpSettings(BaseModel):
    """Email server login. For Gmail, use an app password, not your normal password."""

    host: str = "smtp.gmail.com"
    port: int = Field(default=465, ge=1, le=65535)
    user: str = ""
    app_password: SecretStr = SecretStr("")


class SendingSettings(BaseModel):
    """Safety limits for sending email. Dry-run is on until you switch it off."""

    dry_run: bool = True  # True: log what would be sent, send nothing
    require_review: bool = True  # True: you must approve each draft
    auto_approve_min_score: int | None = Field(default=None, ge=0, le=100)  # None: auto-approve off
    daily_cap: int = Field(default=15, ge=1)  # maximum emails in any rolling 24 hours
    delay_seconds: tuple[int, int] = (90, 240)  # random wait range between two sends


class ExportSettings(BaseModel):
    """Where the Excel tracker is written."""

    xlsx_path: Path = Path("data/applications.xlsx")


class PortalSettings(BaseModel):
    """Settings for filling in company application forms in a browser."""

    state_dir: Path = Path("data/browser")  # saved browser sessions, one file per site


class Settings(BaseSettings):
    """The whole configuration, built from config.yaml, .env and environment variables.

    Values are read in this order (the first one wins): command arguments, environment
    variables with the JOBPILOT_ prefix, .env file, config.yaml, then defaults.
    """

    model_config = SettingsConfigDict(
        env_prefix="JOBPILOT_",
        env_nested_delimiter="__",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: str = "sqlite:///data/jobpilot.db"
    logs_dir: Path = Path("data/logs")
    profiles_dir: Path = Path("profiles")

    search: SearchSettings = Field(default_factory=SearchSettings)
    sources: SourcesSettings = Field(default_factory=SourcesSettings)
    filters: FilterSettings = Field(default_factory=FilterSettings)
    matching: MatchingSettings = Field(default_factory=MatchingSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)
    smtp: SmtpSettings = Field(default_factory=SmtpSettings)
    sending: SendingSettings = Field(default_factory=SendingSettings)
    export: ExportSettings = Field(default_factory=ExportSettings)
    portal: PortalSettings = Field(default_factory=PortalSettings)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        """Tell pydantic where to look for values, in priority order (see the class docstring)."""
        config_path = _CONFIG_PATH.get()
        sources: list[PydanticBaseSettingsSource] = [
            init_settings,
            env_settings,
            dotenv_settings,
        ]
        if config_path.is_file():
            sources.append(YamlConfigSettingsSource(settings_cls, yaml_file=config_path))
        sources.append(file_secret_settings)
        return tuple(sources)


def load_settings(
    config_path: Path = Path("config.yaml"),
    env_file: Path | None = Path(".env"),
) -> Settings:
    """Load and validate settings from YAML and .env.

    Raises ConfigError with a readable message if anything is invalid.
    """
    token = _CONFIG_PATH.set(config_path)
    try:
        kwargs: dict[str, Any] = {}
        if env_file is not None:
            kwargs["_env_file"] = env_file
        return Settings(**kwargs)
    except (ValidationError, yaml.YAMLError, OSError) as exc:
        raise ConfigError(f"Failed to load settings: {exc}") from exc
    finally:
        _CONFIG_PATH.reset(token)


def load_profile(
    profile_name: str = "default",
    profiles_dir: Path = Path("profiles"),
) -> CandidateProfile:
    """Load a candidate profile from `profiles/<name>/profile.yaml`."""
    # e.g. profiles/default/profile.yaml
    profile_path = profiles_dir / profile_name / "profile.yaml"
    if not profile_path.is_file():
        raise ProfileError(f"Profile file not found: {profile_path}")
    try:
        raw = yaml.safe_load(profile_path.read_text(encoding="utf-8")) or {}
        return CandidateProfile.model_validate(raw)
    except (ValidationError, yaml.YAMLError, OSError) as exc:
        raise ProfileError(f"Invalid profile at {profile_path}: {exc}") from exc
