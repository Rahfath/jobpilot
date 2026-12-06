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
from jobpilot.core.models import CandidateProfile, WorkType

_CONFIG_PATH: ContextVar[Path] = ContextVar("_CONFIG_PATH", default=Path("config.yaml"))


class SearchSettings(BaseModel):
    keywords: list[str] = Field(default_factory=lambda: ["web developer", "digital marketing"])
    country: str | None = "qatar"
    work_type: WorkType = WorkType.ANY
    posted_within_days: int = Field(default=7, ge=1, le=60)
    results_per_keyword: int = Field(default=50, ge=1, le=500)


class JobSpySettings(BaseModel):
    sites: list[str] = Field(default_factory=lambda: ["indeed", "google", "bayt"])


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


class SourcesSettings(BaseModel):
    jobspy: JobSpySettings = Field(default_factory=JobSpySettings)
    html: list[HtmlBoardSettings] = Field(default_factory=list)


class FilterSettings(BaseModel):
    allow_portal_jobs: bool = False  # keep postings with no email if they sit on a known ATS
    company_blacklist: list[str] = Field(default_factory=list)
    exclude_title_words: list[str] = Field(default_factory=lambda: ["intern", "driver", "nurse"])
    treat_unknown_work_type_as: WorkType = WorkType.ONSITE
    skip_company_applied_within_days: int = Field(default=30, ge=0)


class MatchingSettings(BaseModel):
    embed_model: str = "BAAI/bge-small-en-v1.5"
    model_cache_dir: Path = Path("data/models")
    threads: int = Field(default=2, ge=1)
    embed_threshold: float = Field(default=0.55, ge=0.0, le=1.0)
    min_llm_score: int = Field(default=70, ge=0, le=100)
    max_llm_calls_per_run: int = Field(default=40, ge=1)


class LLMSettings(BaseModel):
    base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    model: str = "gemini-2.5-flash"
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    timeout_seconds: int = Field(default=60, ge=1)
    api_key: SecretStr | None = None


class SmtpSettings(BaseModel):
    host: str = "smtp.gmail.com"
    port: int = Field(default=465, ge=1, le=65535)
    user: str = ""
    app_password: SecretStr = SecretStr("")


class SendingSettings(BaseModel):
    dry_run: bool = True
    require_review: bool = True
    auto_approve_min_score: int | None = Field(default=None, ge=0, le=100)
    daily_cap: int = Field(default=15, ge=1)
    delay_seconds: tuple[int, int] = (90, 240)


class ExportSettings(BaseModel):
    xlsx_path: Path = Path("data/applications.xlsx")


class PortalSettings(BaseModel):
    state_dir: Path = Path("data/browser")  # saved browser sessions, one file per site


class Settings(BaseSettings):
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
    """Load and validate settings from YAML and .env."""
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
    profile_path = profiles_dir / profile_name / "profile.yaml"
    if not profile_path.is_file():
        raise ProfileError(f"Profile file not found: {profile_path}")
    try:
        raw = yaml.safe_load(profile_path.read_text(encoding="utf-8")) or {}
        return CandidateProfile.model_validate(raw)
    except (ValidationError, yaml.YAMLError, OSError) as exc:
        raise ProfileError(f"Invalid profile at {profile_path}: {exc}") from exc
