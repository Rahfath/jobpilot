"""Job source registry."""

from __future__ import annotations

from jobpilot.core.config import SourcesSettings
from jobpilot.sources.base import JobSource
from jobpilot.sources.html_source import HtmlSource
from jobpilot.sources.jobspy_source import JobSpySource
from jobpilot.sources.wordpress_source import WordPressSource


def build_sources(cfg: SourcesSettings) -> list[JobSource]:
    """Instantiate enabled job sources from configuration."""
    sources: list[JobSource] = []
    if cfg.jobspy.sites:
        sources.append(JobSpySource(cfg.jobspy.sites, cfg.jobspy.min_interval_minutes))
    sources.extend(HtmlSource(board) for board in cfg.html)
    sources.extend(WordPressSource(board) for board in cfg.wordpress)
    return sources
