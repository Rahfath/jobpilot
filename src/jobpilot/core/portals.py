"""Recognises applicant-tracking-system (ATS) portal URLs. Pure functions, no I/O.

An ATS is the software a company uses to take applications (for example
Greenhouse or Lever). Jobs on these sites are applied for through a web form,
not by email.
"""

from __future__ import annotations

from urllib.parse import urlparse

# Map each known ATS name to the web domains it uses.
_PORTAL_DOMAINS: dict[str, tuple[str, ...]] = {
    "greenhouse": ("greenhouse.io",),
    "lever": ("lever.co",),
}


def detect_portal(url: str | None) -> str | None:
    """Return the ATS name ('greenhouse' or 'lever') for a job URL, or None."""
    if not url:
        return None
    host = (urlparse(url).hostname or "").lower()  # e.g. "boards.greenhouse.io"
    for name, domains in _PORTAL_DOMAINS.items():
        # Match the domain itself or any subdomain of it.
        if any(host == d or host.endswith(f".{d}") for d in domains):
            return name
    return None
