"""The portal session explains how to install Playwright when the extra is missing."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from jobpilot.core.errors import PortalError
from jobpilot.delivery.portal.session import browser_page


def test_missing_playwright_gives_install_hint(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.sync_api", None)
    with (
        pytest.raises(PortalError, match="uv sync --extra portal"),
        browser_page("lever", tmp_path),
    ):
        pass
