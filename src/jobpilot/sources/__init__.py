"""Job source registry."""

from __future__ import annotations

from jobpilot.core.config import SourcesSettings
from jobpilot.sources.base import JobSource
from jobpilot.sources.jobspy_source import JobSpySource


def build_sources(cfg: SourcesSettings) -> list[JobSource]:
    """Instantiate enabled job sources from configuration."""
    sources: list[JobSource] = []
    if cfg.jobspy.sites:
        sources.append(JobSpySource(cfg.jobspy.sites))
    return sources
