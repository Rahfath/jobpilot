"""Reads jobpilot.log for the Logs page: newest first, filtered by level, secrets masked."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# Minimum severity for each filter on the Logs page.
LEVEL_FILTERS: dict[str, int] = {"all": 0, "warnings": 30, "errors": 40}
_LEVEL_NUMBER = {"DEBUG": 10, "INFO": 20, "WARNING": 30, "ERROR": 40, "CRITICAL": 50}

# One log line, as written by core/logging.py: "time | LEVEL | logger | message".
_LINE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ \| (\w+)\s*\| ([^|]*?) \| (.*)$")

# Anything that looks like a key or password is hidden before it is shown or downloaded.
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"(?i)\b(api[_-]?key|app[_-]?password|password|passwd|secret|token)\b(\s*[=:]\s*)\S+"
        ),
        r"\1\2***",
    ),
    (re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+"), "Bearer ***"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{10,}"), "***"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"), "***"),
    # Gmail app passwords: sixteen letters, often shown in four groups of four.
    (re.compile(r"\b[a-z]{4}(?: [a-z]{4}){3}\b"), "***"),
)

DEFAULT_TAIL_BYTES = 1_000_000  # the page reads only the end of the file, so it stays fast
MAX_DOWNLOAD_BYTES = 5_000_000


@dataclass(frozen=True)
class LogEntry:
    """One log message. Extra lines (such as a traceback) are kept in `message`."""

    time: str
    level: str
    logger: str
    message: str


def mask_secrets(text: str) -> str:
    """Replace anything that looks like an API key, token or password with ***."""
    for pattern, replacement in _SECRET_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def parse_entries(text: str) -> list[LogEntry]:
    """Turn log text into entries, oldest first. Lines that do not start an entry belong to
    the one before (tracebacks); lines before the first entry are ignored."""
    entries: list[LogEntry] = []
    for line in text.splitlines():
        match = _LINE.match(line)
        if match:
            time, level, logger, message = match.groups()
            entries.append(LogEntry(time, level.upper(), logger.strip(), message))
        elif entries and line.strip():
            last = entries[-1]
            entries[-1] = LogEntry(last.time, last.level, last.logger, f"{last.message}\n{line}")
    return entries


def _read_tail(path: Path, max_bytes: int) -> str:
    """The last `max_bytes` of a file as text. A cut-off first line is dropped."""
    with path.open("rb") as handle:
        size = handle.seek(0, 2)
        start = max(0, size - max_bytes)
        handle.seek(start)
        raw = handle.read()
    text = raw.decode("utf-8", errors="replace")
    if start > 0 and "\n" in text:
        text = text.split("\n", 1)[1]  # the first line was cut in the middle
    return text


def read_log_entries(
    path: Path,
    *,
    level: str = "all",
    limit: int = 200,
    tail_bytes: int = DEFAULT_TAIL_BYTES,
) -> list[LogEntry]:
    """The newest `limit` entries at or above the chosen level, newest first, secrets masked.

    Returns an empty list when the file does not exist yet.
    """
    if not path.is_file():
        return []
    minimum = LEVEL_FILTERS.get(level, 0)
    entries = parse_entries(_read_tail(path, tail_bytes))
    kept = [e for e in entries if _LEVEL_NUMBER.get(e.level, 20) >= minimum]
    newest = kept[-limit:][::-1]
    return [LogEntry(e.time, e.level, e.logger, mask_secrets(e.message)) for e in newest]


def masked_log_text(path: Path, *, max_bytes: int = MAX_DOWNLOAD_BYTES) -> str:
    """The end of the log file with secrets masked, for the download button."""
    if not path.is_file():
        return ""
    return mask_secrets(_read_tail(path, max_bytes))
