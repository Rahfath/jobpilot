"""Unit tests for `core/settings_store.py`: atomic writes, .env secrets, and PDF validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from jobpilot.core.config import Settings
from jobpilot.core.models import CandidateProfile, WorkType
from jobpilot.core.settings_store import (
    masked_secrets_status,
    save_cv_pdf,
    save_profile,
    save_settings,
    write_env_secrets,
)


def test_save_settings_round_trip_and_secrets_only_in_env(tmp_path: Path) -> None:
    cfg_path = tmp_path / "config.yaml"
    env_path = tmp_path / ".env"

    base = Settings(
        _env_file=None,
        database_url=f"sqlite:///{(tmp_path / 'data' / 'jobpilot.db').as_posix()}",
    )
    base.search.keywords = ["python", "fastapi"]
    base.search.work_type = WorkType.REMOTE
    base.sending.daily_cap = 10

    reloaded = save_settings(
        base,
        config_path=cfg_path,
        env_path=env_path,
        llm_api_key="super-secret-ai-key",
        smtp_user="alice@gmail.com",
        smtp_app_password="abcd efgh ijkl mnop",
    )

    assert reloaded.search.keywords == ["python", "fastapi"]
    assert reloaded.search.work_type == WorkType.REMOTE
    assert reloaded.sending.daily_cap == 10

    yaml_text = cfg_path.read_text(encoding="utf-8")
    env_text = env_path.read_text(encoding="utf-8")
    assert "super-secret-ai-key" not in yaml_text
    assert "abcd efgh ijkl mnop" not in yaml_text
    assert "JOBPILOT_LLM__API_KEY=super-secret-ai-key" in env_text
    assert "JOBPILOT_SMTP__USER=alice@gmail.com" in env_text
    assert 'JOBPILOT_SMTP__APP_PASSWORD="abcd efgh ijkl mnop"' in env_text

    status = masked_secrets_status(reloaded)
    assert status.has_llm_key is True
    assert status.has_smtp_user is True
    assert status.has_smtp_password is True


def test_write_env_secrets_preserves_other_lines(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    env_path.write_text(
        "# comment\nOTHER_VAR=keep-me\nJOBPILOT_LLM__API_KEY=old\n", encoding="utf-8"
    )

    write_env_secrets(env_path, {"JOBPILOT_LLM__API_KEY": "new-key"})
    text = env_path.read_text(encoding="utf-8")
    assert "# comment" in text
    assert "OTHER_VAR=keep-me" in text
    assert "JOBPILOT_LLM__API_KEY=new-key" in text


def test_save_profile_round_trip(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    profile = CandidateProfile(
        name="Alice",
        email="alice@example.com",
        signature="Regards,\nAlice",
        resumes={"it": Path("cv_it.pdf")},
    )
    saved = save_profile(profile, profile_name="default", profiles_dir=profiles_dir)
    assert saved.name == "Alice"
    assert (profiles_dir / "default" / "profile.yaml").is_file()


def test_save_cv_pdf_accepts_pdf_and_rejects_non_pdf(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    variant, rel = save_cv_pdf(
        profile_name="default",
        profiles_dir=profiles_dir,
        variant="Web Dev!",
        filename="resume.PDF",
        data=b"%PDF-1.4\nhello",
    )
    assert variant == "web_dev"
    assert rel == Path("resume.pdf")  # the uploaded name is kept
    assert (profiles_dir / "default" / "resume.pdf").is_file()

    with pytest.raises(ValueError, match="Only PDF files"):
        save_cv_pdf(
            profile_name="default",
            profiles_dir=profiles_dir,
            variant="it",
            filename="resume.docx",
            data=b"%PDF-1.4\n",
        )

    with pytest.raises(ValueError, match="not a valid PDF"):
        save_cv_pdf(
            profile_name="default",
            profiles_dir=profiles_dir,
            variant="it",
            filename="fake.pdf",
            data=b"MZ-not-a-pdf",
        )


def test_cv_keeps_its_own_name_and_never_overwrites_another_variants_file(tmp_path: Path) -> None:
    profiles_dir = tmp_path / "profiles"
    folder = profiles_dir / "default"
    pdf = b"%PDF-1.4\nbody"

    # Folders and odd characters are removed from the name; the rest is kept.
    _, first = save_cv_pdf(
        profiles_dir=profiles_dir,
        variant="web",
        filename="C:\\Users\\me\\My CV (2026)?.pdf",
        data=pdf,
    )
    assert first == Path("My CV (2026).pdf")
    assert (folder / first).is_file()

    # Another variant uploading a file with the same name gets a different name.
    _, second = save_cv_pdf(
        profiles_dir=profiles_dir,
        variant="marketing",
        filename="My CV (2026)?.pdf",
        data=b"%PDF-1.4\nother",
        resumes={"web": first},
    )
    assert second == Path("My CV (2026) (2).pdf")
    assert (folder / first).read_bytes() == pdf  # the first CV is untouched

    # Re-uploading a variant with a new name replaces its old file.
    _, third = save_cv_pdf(
        profiles_dir=profiles_dir,
        variant="web",
        filename="Jane Doe CV.pdf",
        data=pdf,
        resumes={"web": first, "marketing": second},
    )
    assert third == Path("Jane Doe CV.pdf")
    assert not (folder / first).exists()
    assert (folder / second).is_file()  # the other variant's file stays
