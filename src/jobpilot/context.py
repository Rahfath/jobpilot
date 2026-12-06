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
    """Lazy service container shared across CLI commands and pipeline stages."""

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
