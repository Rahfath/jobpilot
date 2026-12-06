"""Visible Playwright browser with a saved session per site, so you log in only once."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from jobpilot.core.errors import PortalError
from jobpilot.delivery.portal.base import FormPage


@contextmanager
def browser_page(site: str, state_dir: Path) -> Iterator[FormPage]:
    """Open a headed Chromium page, restoring and re-saving cookies for `site`."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise PortalError(
            "Playwright is not installed. Run: uv sync --extra portal "
            "&& uv run playwright install chromium"
        ) from exc

    state_file = state_dir / f"{site}.json"
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=False)  # visible: you solve CAPTCHAs and logins
        context = browser.new_context(
            storage_state=str(state_file) if state_file.is_file() else None
        )
        try:
            yield context.new_page()
        finally:
            state_dir.mkdir(parents=True, exist_ok=True)
            context.storage_state(path=str(state_file))
            context.close()
            browser.close()
