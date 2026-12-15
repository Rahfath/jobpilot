"""The Logs page: parsing, level filter, newest first, secret masking and download."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from jobpilot.core.config import Settings
from jobpilot.core.logview import mask_secrets, parse_entries, read_log_entries
from jobpilot.ui.server import create_app

_SECRET_KEY = "sk-abcdefghijklmnop123456"
LOG = (
    "2026-12-15 10:00:01,100 | INFO     | jobpilot.pipeline.runner | "
    "Also searching for titles from your CV: QA engineer\n"
    "2026-12-15 10:00:02,200 | WARNING  | jobpilot.sources.jobspy | "
    "response status code 429 (blocked)\n"
    f"2026-12-15 10:00:03,300 | ERROR    | jobpilot.pipeline.runner | "
    f"LLM scoring failed with api_key={_SECRET_KEY}\n"
    "Traceback (most recent call last):\n"
    '  File "x.py", line 1, in <module>\n'
    "ValueError: boom\n"
    "2026-12-15 10:00:04,400 | DEBUG    | jobpilot.test | "
    "Authorization: Bearer abc.def-123 and password: hunter2\n"
)


def _settings(tmp_path: Path, logs_dir: Path) -> Settings:
    return Settings(
        _env_file=None,
        logs_dir=logs_dir,
        database_url=f"sqlite:///{(tmp_path / 'j.db').as_posix()}",
    )


def test_parse_keeps_tracebacks_with_their_message() -> None:
    entries = parse_entries(LOG)
    assert [e.level for e in entries] == ["INFO", "WARNING", "ERROR", "DEBUG"]
    assert entries[2].message.endswith("ValueError: boom")
    assert "Traceback" in entries[2].message
    assert entries[0].time == "2026-12-15 10:00:01"
    assert entries[0].logger == "jobpilot.pipeline.runner"


def test_secrets_are_masked() -> None:
    text = mask_secrets(
        f"api_key={_SECRET_KEY} Bearer abc.def password: hunter2 "
        "AIzaSyA1234567890abcdefghijk app abcd efgh ijkl mnop done"
    )
    for secret in (_SECRET_KEY, "abc.def", "hunter2", "AIzaSyA1234567890", "abcd efgh"):
        assert secret not in text
    assert "api_key=***" in text and text.endswith("done")
    assert mask_secrets("Cycle 3 complete: 0 found") == "Cycle 3 complete: 0 found"


def test_read_is_newest_first_filtered_limited_and_masked(tmp_path: Path) -> None:
    path = tmp_path / "jobpilot.log"
    path.write_text(LOG, encoding="utf-8")

    everything = read_log_entries(path)
    assert [e.level for e in everything] == ["DEBUG", "ERROR", "WARNING", "INFO"]  # newest first
    assert _SECRET_KEY not in everything[1].message
    assert [e.level for e in read_log_entries(path, level="warnings")] == ["ERROR", "WARNING"]
    assert [e.level for e in read_log_entries(path, level="errors")] == ["ERROR"]
    assert len(read_log_entries(path, limit=2)) == 2
    assert read_log_entries(tmp_path / "missing.log") == []
    unknown = read_log_entries(path, level="nonsense")  # an unknown filter shows everything
    assert len(unknown) == 4


def test_only_the_end_of_a_big_file_is_read(tmp_path: Path) -> None:
    path = tmp_path / "jobpilot.log"
    old = "".join(f"2026-12-15 09:00:00,000 | INFO     | x | old {i}\n" for i in range(2000))
    path.write_text(old + LOG, encoding="utf-8")

    entries = read_log_entries(path, limit=500, tail_bytes=2000)

    assert entries[0].level == "DEBUG"  # the newest lines are there
    assert len(entries) < 40  # far fewer than the 2000 old lines
    # A line cut in the middle was dropped, not parsed as garbage.
    assert all(e.time.startswith("2026-12-15") for e in entries)


def test_logs_page_list_and_download(tmp_path: Path) -> None:
    logs_dir = tmp_path / "data" / "logs"
    logs_dir.mkdir(parents=True)
    (logs_dir / "jobpilot.log").write_text(LOG, encoding="utf-8")
    settings = _settings(tmp_path, logs_dir)
    client = TestClient(create_app(settings_loader=lambda: settings))

    page = client.get("/logs")
    assert page.status_code == 200
    assert "Logs" in page.text and "429" in page.text
    assert "Also searching for titles from your CV" in page.text
    assert _SECRET_KEY not in page.text and "hunter2" not in page.text

    errors = client.get("/logs/list?level=errors").text
    assert "LLM scoring failed" in errors and "Also searching" not in errors
    assert "Nothing logged yet" not in errors

    download = client.get("/logs/download")
    assert download.status_code == 200
    assert download.headers["content-disposition"].startswith("attachment")
    assert "hunter2" not in download.text and _SECRET_KEY not in download.text
    assert "response status code 429" in download.text

    # With no log file yet the page explains instead of failing.
    empty_settings = _settings(tmp_path, tmp_path / "none")
    empty = TestClient(create_app(settings_loader=lambda: empty_settings)).get("/logs")
    assert "Nothing logged yet" in empty.text
