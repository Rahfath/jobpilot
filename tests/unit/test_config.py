"""Unit tests for configuration and profile loading."""
from __future__ import annotations

from pathlib import Path

import pytest

from jobpilot.core.config import load_profile, load_settings
from jobpilot.core.errors import ProfileError
from jobpilot.core.models import WorkType


def test_load_settings_from_yaml_and_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "search:\n"
        "  country: germany\n"
        "  work_type: remote\n"
        "llm:\n"
        "  model: gpt-4o-mini\n",
        encoding="utf-8",
    )
    env_file = tmp_path / ".env"
    env_file.write_text(
        "JOBPILOT_LLM__API_KEY=secret-test-key\n"
        "JOBPILOT_SMTP__USER=me@example.com\n"
        "JOBPILOT_SMTP__APP_PASSWORD=abcd-efgh-ijkl-mnop\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("JOBPILOT_LLM__API_KEY", raising=False)
    monkeypatch.delenv("JOBPILOT_SMTP__USER", raising=False)
    monkeypatch.delenv("JOBPILOT_SMTP__APP_PASSWORD", raising=False)

    settings = load_settings(config_path=config_file, env_file=env_file)

    assert settings.search.country == "germany"
    assert settings.search.work_type is WorkType.REMOTE
    assert settings.llm.model == "gpt-4o-mini"
    assert settings.llm.api_key is not None
    assert settings.llm.api_key.get_secret_value() == "secret-test-key"
    assert "secret-test-key" not in repr(settings.llm)
    assert settings.smtp.user == "me@example.com"
    assert settings.smtp.app_password.get_secret_value() == "abcd-efgh-ijkl-mnop"


def test_load_profile_valid_and_missing(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    default_dir = profiles_dir / "default"
    default_dir.mkdir(parents=True)
    (default_dir / "profile.yaml").write_text(
        "name: Jane Doe\n"
        "resumes:\n"
        "  web: cv_web.pdf\n",
        encoding="utf-8",
    )

    profile = load_profile("default", profiles_dir=profiles_dir)
    assert profile.name == "Jane Doe"
    assert profile.resumes["web"] == Path("cv_web.pdf")

    with pytest.raises(ProfileError):
        load_profile("missing", profiles_dir=profiles_dir)
