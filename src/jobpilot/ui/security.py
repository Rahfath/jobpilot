"""Local-web security helpers: Host/Origin checks and per-session CSRF tokens."""

from __future__ import annotations

import secrets
from urllib.parse import urlparse

from fastapi import HTTPException, Request, status

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
_LOCAL_HOSTS = {"127.0.0.1", "localhost"}


def generate_csrf_token() -> str:
    """Create a fresh per-session random token."""
    return secrets.token_urlsafe(32)


def _is_local_host(host: str) -> bool:
    return host.lower() in _LOCAL_HOSTS


async def verify_request_security(request: Request) -> None:
    """Enforce localhost-only Host/Origin and per-session CSRF token on state-changing requests."""
    if request.method in _SAFE_METHODS:
        return

    raw_host = (request.headers.get("host") or "").split(":")[0].strip().lower()
    is_testclient = raw_host == "testserver"
    if not (_is_local_host(raw_host) or is_testclient):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Requests are only allowed from localhost.",
        )

    origin = request.headers.get("origin")
    if origin:
        parsed = urlparse(origin)
        origin_host = (parsed.hostname or "").lower()
        allowed = _is_local_host(origin_host) or (is_testclient and origin_host == "testserver")
        if not allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Cross-origin requests are not allowed.",
            )

    expected_token: str = getattr(request.app.state, "csrf_token", "")
    provided_token = request.headers.get("x-csrf-token")
    if not provided_token:
        content_type = request.headers.get("content-type", "")
        if (
            "application/x-www-form-urlencoded" in content_type
            or "multipart/form-data" in content_type
        ):
            form = await request.form()
            raw_val = form.get("_csrf_token")
            provided_token = raw_val if isinstance(raw_val, str) else None

    if not expected_token or not provided_token:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Missing session security token.",
        )
    if not secrets.compare_digest(provided_token, expected_token):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid session security token.",
        )
