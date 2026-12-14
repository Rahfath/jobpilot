"""Atomic settings, profile, CV PDF, and .env secret storage."""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from jobpilot.core.config import Settings, load_profile, load_settings
from jobpilot.core.errors import ProfileError
from jobpilot.core.models import CandidateProfile

_SAFE_VARIANT_RE = re.compile(r"[^a-z0-9_-]+")


@dataclass(frozen=True)
class MaskedSecretsStatus:
    """Boolean status of secrets without ever exposing their values."""

    has_llm_key: bool
    has_smtp_user: bool
    has_smtp_password: bool


def atomic_write_text(path: Path, content: str) -> None:
    """Write text atomically using a temp file in the same directory and os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def masked_secrets_status(settings: Settings) -> MaskedSecretsStatus:
    """Return whether each secret is configured, never returning secret text."""
    llm_key = settings.llm.api_key.get_secret_value().strip() if settings.llm.api_key else ""
    smtp_user = settings.smtp.user.strip()
    smtp_pass = settings.smtp.app_password.get_secret_value().strip()
    return MaskedSecretsStatus(
        has_llm_key=bool(llm_key),
        has_smtp_user=bool(smtp_user),
        has_smtp_password=bool(smtp_pass),
    )


def _format_env_value(value: str) -> str:
    """Format a .env value, quoting if it contains spaces, quotes, or '#'."""
    if any(ch in value for ch in (" ", "\t", "#", '"', "'")):
        escaped = value.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{escaped}"'
    return value


def write_env_secrets(env_path: Path, updates: dict[str, str]) -> None:
    """Update specific keys in `.env` atomically, preserving other lines."""
    clean_updates = {
        k: v.replace("\r", "").replace("\n", "").strip() for k, v in updates.items() if v.strip()
    }
    if not clean_updates:
        if not env_path.exists():
            atomic_write_text(env_path, "")
        return

    lines: list[str] = []
    if env_path.is_file():
        lines = env_path.read_text(encoding="utf-8").splitlines()

    seen: set[str] = set()
    new_lines: list[str] = []
    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in line:
            new_lines.append(line)
            continue
        key = line.split("=", 1)[0].strip()
        if key in clean_updates:
            new_lines.append(f"{key}={_format_env_value(clean_updates[key])}")
            seen.add(key)
        else:
            new_lines.append(line)

    for key, val in clean_updates.items():
        if key not in seen:
            new_lines.append(f"{key}={_format_env_value(val)}")

    atomic_write_text(env_path, "\n".join(new_lines) + "\n")


def save_settings(
    settings: Settings,
    *,
    config_path: Path = Path("config.yaml"),
    env_path: Path = Path(".env"),
    llm_api_key: str | None = None,
    smtp_user: str | None = None,
    smtp_app_password: str | None = None,
) -> Settings:
    """Validate and save non-secret settings to config.yaml and secrets only to .env."""
    # Re-validate via Settings model before writing anything.
    raw_dump: dict[str, Any] = settings.model_dump(
        mode="json",
        exclude={
            "llm": {"api_key"},
            "smtp": {"user", "app_password"},
        },
    )
    yaml_text = yaml.safe_dump(raw_dump, sort_keys=False, allow_unicode=True)
    atomic_write_text(config_path, yaml_text)

    env_updates: dict[str, str] = {}
    if llm_api_key is not None and llm_api_key.strip():
        env_updates["JOBPILOT_LLM__API_KEY"] = llm_api_key.strip()
    if smtp_user is not None and smtp_user.strip():
        env_updates["JOBPILOT_SMTP__USER"] = smtp_user.strip()
    if smtp_app_password is not None and smtp_app_password.strip():
        env_updates["JOBPILOT_SMTP__APP_PASSWORD"] = smtp_app_password.strip()

    if env_updates:
        write_env_secrets(env_path, env_updates)

    return load_settings(config_path=config_path, env_file=env_path)


def save_profile(
    profile: CandidateProfile,
    *,
    profile_name: str = "default",
    profiles_dir: Path = Path("profiles"),
) -> CandidateProfile:
    """Validate and atomically save `profiles/<name>/profile.yaml`."""
    validated = CandidateProfile.model_validate(profile.model_dump())
    profile_path = profiles_dir / profile_name / "profile.yaml"
    data = validated.model_dump(mode="json")
    yaml_text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True)
    atomic_write_text(profile_path, yaml_text)
    return validated


def load_or_default_profile(
    profile_name: str = "default",
    profiles_dir: Path = Path("profiles"),
) -> CandidateProfile:
    """Load an existing profile or return a starter CandidateProfile."""
    try:
        return load_profile(profile_name, profiles_dir)
    except ProfileError:
        return CandidateProfile(
            name="",
            email="",
            phone="",
            linkedin="",
            signature="",
            resumes={},
        )


def sanitize_variant_name(variant: str) -> str:
    """Normalize a CV variant label into a safe filename stem."""
    cleaned = _SAFE_VARIANT_RE.sub("_", variant.strip().lower()).strip("_-")
    return cleaned or "cv"


def save_cv_pdf(
    *,
    profile_name: str = "default",
    profiles_dir: Path = Path("profiles"),
    variant: str,
    filename: str,
    data: bytes,
) -> tuple[str, Path]:
    """Validate that an upload is a real PDF and save it under the profile folder."""
    if not filename.lower().endswith(".pdf"):
        raise ValueError("Only PDF files (.pdf) are allowed.")
    if not data.startswith(b"%PDF-"):
        raise ValueError("The uploaded file is not a valid PDF document.")

    safe_variant = sanitize_variant_name(variant)
    profile_dir = (profiles_dir / profile_name).resolve()
    profile_dir.mkdir(parents=True, exist_ok=True)
    dest_name = f"cv_{safe_variant}.pdf"
    dest_path = (profile_dir / dest_name).resolve()
    if dest_path.parent != profile_dir:
        raise ValueError("Invalid CV filename.")

    fd, tmp_name = tempfile.mkstemp(dir=profile_dir, prefix=".cv_", suffix=".tmp")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, dest_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise

    return safe_variant, Path(dest_name)
