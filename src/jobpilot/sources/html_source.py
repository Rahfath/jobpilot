"""Config-driven HTML job board: httpx for fetching, selectolax (C parser) for CSS selectors."""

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

log = logging.getLogger(__name__)

_USER_AGENT = "Mozilla/5.0 (compatible; jobpilot/0.1; personal job search)"


def _node_text(node: Node | None) -> str | None:
    if node is None:
        return None
    return node.text(separator=" ", strip=True) or None


class HtmlSource:
    """Scrapes one board described by `HtmlBoardSettings`."""

    def __init__(
        self,
        board: HtmlBoardSettings,
        *,
        client: httpx.Client | None = None,
        sleep: object = time.sleep,
    ) -> None:
        self.name = f"html:{board.name}"
        self._board = board
        self._client = client or httpx.Client(
            headers={"User-Agent": _USER_AGENT}, timeout=20.0, follow_redirects=True
        )
        self._sleep = sleep

    def _pause(self) -> None:
        if callable(self._sleep) and self._board.delay_seconds:
            self._sleep(self._board.delay_seconds)

    def fetch(self, criteria: SearchCriteria) -> Iterator[JobPosting]:
        for keyword in criteria.keywords:
            url = self._board.url.format(
                keyword=quote_plus(keyword), country=quote_plus(criteria.country or "")
            )
            try:
                response = self._client.get(url)
                response.raise_for_status()
            except httpx.HTTPError:  # a blocked board must not end the whole run
                log.exception("HTML board %s failed for keyword %r", self._board.name, keyword)
                continue
            postings = self._parse(response.text, str(response.url))
            yield from postings[: criteria.results_per_keyword]
            self._pause()

    def _parse(self, html: str, page_url: str) -> list[JobPosting]:
        board = self._board
        tree = HTMLParser(html)
        base = board.base_url or page_url
        postings: list[JobPosting] = []
        for card in tree.css(board.item):
            title = _node_text(card.css_first(board.title))
            if not title:
                continue
            link: str | None = None
            if board.link:
                anchor = card.css_first(board.link)
                href = anchor.attributes.get("href") if anchor is not None else None
                link = urljoin(base, href) if href else None
            description = (
                _node_text(card.css_first(board.description)) if board.description else None
            ) or ""
            if board.fetch_details and link:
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
        self._pause()
        try:
            response = self._client.get(url)
            response.raise_for_status()
        except httpx.HTTPError:
            log.warning("Could not fetch posting detail %s", url)
            return None
        body = HTMLParser(response.text).body
        return _node_text(body)
