"""Builds each service once, on first use. A command pays only for what it touches:
`jobpilot status` never loads the embedding model or the AI client."""
from __future__ import annotations

from jobpilot.core.config import Settings
from jobpilot.infra.db import create_session_factory
from jobpilot.infra.repository import JobRepository


class AppContext:
    """Lazy service container shared across CLI commands and pipeline stages."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.repo = JobRepository(create_session_factory(settings.database_url))
