"""Recognises applicant-tracking-system (ATS) portal URLs. Pure functions, no I/O."""

from __future__ import annotations

from urllib.parse import urlparse

_PORTAL_DOMAINS: dict[str, tuple[str, ...]] = {
    "greenhouse": ("greenhouse.io",),
    "lever": ("lever.co",),
}


def detect_portal(url: str | None) -> str | None:
    """Return the ATS name ('greenhouse' or 'lever') for a job URL, or None."""
    if not url:
        return None
    host = (urlparse(url).hostname or "").lower()
    for name, domains in _PORTAL_DOMAINS.items():
        if any(host == d or host.endswith(f".{d}") for d in domains):
            return name
    return None
