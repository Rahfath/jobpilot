"""Portal adapter protocol and a selector-driven base class shared by Greenhouse and Lever.

An adapter knows how to fill in one kind of application form. The shared base
class does most of the work, so a new form type only needs a list of CSS selectors.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from jobpilot.core.errors import PortalError
from jobpilot.core.portals import detect_portal


@dataclass(frozen=True)
class PortalApplication:
    """Everything an adapter may type into a form."""

    name: str  # full name as in your profile
    email: str
    phone: str
    linkedin: str
    resume: Path  # CV PDF to upload
    cover_note: str = ""  # the drafted cover text

    @property
    def first_name(self) -> str:
        """First word of the full name."""
        return self.name.split(" ", 1)[0] if self.name else ""

    @property
    def last_name(self) -> str:
        """Everything after the first word of the full name."""
        parts = self.name.split(" ", 1)
        return parts[1] if len(parts) > 1 else ""


class FormPage(Protocol):
    """The slice of Playwright's sync `Page` the adapters use (lets tests pass a fake)."""

    def goto(self, url: str) -> Any: ...
    def fill(self, selector: str, value: str) -> None: ...
    def set_input_files(self, selector: str, files: str) -> None: ...
    def click(self, selector: str) -> None: ...
    def query_selector(self, selector: str) -> Any: ...
    def evaluate(self, expression: str) -> Any: ...


class PortalAdapter(Protocol):
    """Interface every form adapter follows."""

    name: str

    def can_handle(self, url: str) -> bool: ...  # is this adapter for this URL?
    def apply_url(self, url: str) -> str: ...  # the address of the form itself
    def fill(self, page: FormPage, application: PortalApplication) -> None: ...
    def submit(self, page: FormPage) -> None: ...


class SelectorAdapter:
    """Fills a form from fixed CSS selectors; subclasses only declare the selectors."""

    name = ""
    # PortalApplication attribute -> selectors tried in order (first one present is used)
    text_fields: dict[str, tuple[str, ...]] = {}
    file_selectors: tuple[str, ...] = ()
    cover_selectors: tuple[str, ...] = ()
    submit_selectors: tuple[str, ...] = ()

    def can_handle(self, url: str) -> bool:
        """True when the URL belongs to this adapter's ATS."""
        return detect_portal(url) == self.name

    def apply_url(self, url: str) -> str:
        """By default the job URL is the form URL."""
        return url

    def fill(self, page: FormPage, application: PortalApplication) -> None:
        """Type the text fields, upload the CV and paste the cover note."""
        for attribute, selectors in self.text_fields.items():
            value = str(getattr(application, attribute))
            if value:
                self._fill_first(page, selectors, value)
        self._upload_first(page, self.file_selectors, application.resume)
        if application.cover_note:
            self._fill_first(page, self.cover_selectors, application.cover_note)

    def submit(self, page: FormPage) -> None:
        """Click the first submit button found. Raises PortalError if none exists."""
        for selector in self.submit_selectors:
            if page.query_selector(selector) is not None:
                page.click(selector)
                return
        raise PortalError(f"{self.name}: submit button not found")

    @staticmethod
    def _fill_first(page: FormPage, selectors: tuple[str, ...], value: str) -> bool:
        """Fill the first selector that exists on the page. Returns False if none matched."""
        for selector in selectors:
            if page.query_selector(selector) is not None:
                page.fill(selector, value)
                return True
        return False  # optional field missing on this form; the user sees it at the pause

    @staticmethod
    def _upload_first(page: FormPage, selectors: tuple[str, ...], path: Path) -> bool:
        """Upload the file to the first file input that exists on the page."""
        for selector in selectors:
            if page.query_selector(selector) is not None:
                page.set_input_files(selector, str(path))
                return True
        return False
