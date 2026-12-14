"""Remembers when each job source was last fetched, so `watch` does not hit a site too often.

The state lives in data/source_state.json. A missing or unreadable file is treated as
"never fetched", so the worst case is one extra fetch, never a crash.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

log = logging.getLogger(__name__)


class SourceState:
    """Stores the last successful fetch time per source name."""

    def __init__(self, path: Path = Path("data/source_state.json")) -> None:
        self._path = path

    def _load(self) -> dict[str, str]:
        if not self._path.is_file():
            return {}
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            log.warning("Ignoring unreadable %s", self._path)
            return {}
        if not isinstance(data, dict):
            return {}
        return {str(k): str(v) for k, v in data.items()}

    def last_fetch(self, source_name: str) -> datetime | None:
        """When this source was last fetched, or None if never."""
        raw = self._load().get(source_name)
        if raw is None:
            return None
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            return None

    def is_due(
        self,
        source_name: str,
        interval_minutes: int,
        now: datetime | None = None,
    ) -> bool:
        """True if the source has never been fetched or its wait has passed."""
        last = self.last_fetch(source_name)
        if last is None or interval_minutes <= 0:
            return True
        current = now or datetime.now(UTC)
        return current - last >= timedelta(minutes=interval_minutes)

    def minutes_until_due(
        self,
        source_name: str,
        interval_minutes: int,
        now: datetime | None = None,
    ) -> int:
        """Whole minutes left before the source is due again (0 if already due)."""
        last = self.last_fetch(source_name)
        if last is None:
            return 0
        current = now or datetime.now(UTC)
        remaining = timedelta(minutes=interval_minutes) - (current - last)
        return max(0, int(remaining.total_seconds() // 60) + 1) if remaining > timedelta(0) else 0

    def mark_fetched(self, source_name: str, when: datetime | None = None) -> None:
        """Record a successful fetch time for this source."""
        data = self._load()
        data[source_name] = (when or datetime.now(UTC)).isoformat()
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(json.dumps(data, indent=2), encoding="utf-8")
