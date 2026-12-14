"""Config-driven HTML job board: httpx for fetching, selectolax (C parser) for CSS selectors.

The user describes a board in config.yaml with CSS selectors (where a job
card, title, company and so on can be found). No code is needed for a new board.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Iterator
from urllib.parse import quote_plus, urljoin

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser
from selectolax.lexbor import LexborNode as Node

from jobpilot.core.config import HtmlBoardSettings
from jobpilot.core.models import JobPosting, SearchCriteria
from jobpilot.sources.base import USER_AGENT

log = logging.getLogger(__name__)

_USER_AGENT = USER_AGENT


def _node_text(node: Node | None) -> str | None:
    """Visible text of an HTML element, or None if the element is missing or empty."""
    if node is None:
        return None
    return node.text(separator=" ", strip=True) or None


class HtmlSource:
    """Scrapes one board described by `HtmlBoardSettings`."""

    def __init__(
        self,
        board: HtmlBoardSettings,
        *,
        client: httpx.Client | None = None,  # injected in tests so no real website is called
        sleep: object = time.sleep,  # injected in tests so tests do not wait
    ) -> None:
        self.name = f"html:{board.name}"
        self.min_interval_minutes = board.min_interval_minutes
        self._board = board
        self._client = client or httpx.Client(
            headers={"User-Agent": _USER_AGENT}, timeout=20.0, follow_redirects=True
        )
        self._sleep = sleep

    def _pause(self) -> None:
        """Wait between requests so the website is not overloaded."""
        if callable(self._sleep) and self._board.delay_seconds:
            self._sleep(self._board.delay_seconds)

    def fetch(self, criteria: SearchCriteria) -> Iterator[JobPosting]:
        """Download the search page for each keyword and yield the postings found on it."""
        for keyword in criteria.keywords:
            # Fill {keyword} and {country} placeholders in the configured URL.
            url = self._board.url.format(
                keyword=quote_plus(keyword), country=quote_plus(criteria.country or "")
            )
            try:
                response = self._client.get(url)
                response.raise_for_status()  # raises on HTTP errors such as 403 or 500
            except httpx.HTTPError:  # a blocked board must not end the whole run
                log.exception("HTML board %s failed for keyword %r", self._board.name, keyword)
                continue
            postings = self._parse(response.text, str(response.url))
            yield from postings[: criteria.results_per_keyword]
            self._pause()

    def _parse(self, html: str, page_url: str) -> list[JobPosting]:
        """Turn the page's HTML into postings using the CSS selectors from the config."""
        board = self._board
        tree = HTMLParser(html)
        base = board.base_url or page_url  # used to turn relative links into full links
        postings: list[JobPosting] = []
        for card in tree.css(board.item):  # one card per job
            title = _node_text(card.css_first(board.title))
            if not title:
                continue  # a card without a title is not a job
            link: str | None = None
            if board.link:
                anchor = card.css_first(board.link)
                href = anchor.attributes.get("href") if anchor is not None else None
                link = urljoin(base, href) if href else None
            description = (
                _node_text(card.css_first(board.description)) if board.description else None
            ) or ""
            if board.fetch_details and link:
                # Open the job's own page for the full description.
                description = self._detail_text(link) or description
            postings.append(
                JobPosting(
                    source=self.name,
                    title=title,
                    company=(_node_text(card.css_first(board.company)) if board.company else None)
                    or "Unknown company",
                    description=description,
                    location=_node_text(card.css_first(board.location)) if board.location else None,
                    url=link,
                )
            )
        return postings

    def _detail_text(self, url: str) -> str | None:
        """Download one job's own page and return its visible text, or None on failure."""
        self._pause()
        try:
            response = self._client.get(url)
            response.raise_for_status()
        except httpx.HTTPError:
            log.warning("Could not fetch posting detail %s", url)
            return None
        body = HTMLParser(response.text).body
        return _node_text(body)
