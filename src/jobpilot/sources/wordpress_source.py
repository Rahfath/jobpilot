"""WordPress job sites read through their public REST API (`/wp-json/wp/v2/posts`).

Many local job sites run on WordPress. Each post is one job, and its text usually
contains the apply email. The API needs no login and returns the full text, so no
HTML scraping of listing pages is needed.

Limits of this source: the API has no company field, so the company is inferred
from the apply email's domain. It also has no useful keyword search, so every new
post is fetched and the matching step decides what is relevant.
"""

from __future__ import annotations

import html
import logging
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta

import httpx
from selectolax.lexbor import LexborHTMLParser as HTMLParser

from jobpilot.core.config import WordPressBoardSettings
from jobpilot.core.models import JobPosting, SearchCriteria
from jobpilot.processing.extract import find_emails
from jobpilot.sources.base import USER_AGENT

log = logging.getLogger(__name__)

# Email providers say nothing about the employer, so they are skipped when inferring a company.
_FREE_EMAIL_DOMAINS = frozenset(
    {
        "gmail.com",
        "yahoo.com",
        "hotmail.com",
        "outlook.com",
        "live.com",
        "icloud.com",
        "googlemail.com",
        "protonmail.com",
    }
)
_UNKNOWN_COMPANY = "Unknown company"


def company_from_emails(emails: list[str]) -> str:
    """Guess the employer from the first business email, e.g. careers@macktiles.com -> Macktiles.

    Returns "Unknown company" when no business domain is found.
    """
    for address in emails:
        domain = address.rsplit("@", 1)[-1].lower()
        if domain in _FREE_EMAIL_DOMAINS or "." not in domain:
            continue
        label = domain.split(".")[0]  # "macktiles" from "macktiles.com" or "co.uk" style domains
        if label in {"mail", "email", "careers", "jobs", "hr", "info"}:
            continue
        return label.replace("-", " ").title()
    return _UNKNOWN_COMPANY


def _post_text(rendered_html: str) -> str:
    """Visible text of a post's HTML body, with whitespace kept between blocks."""
    body = HTMLParser(rendered_html).body
    if body is None:
        return ""
    return body.text(separator="\n", strip=True)


class WordPressSource:
    """Reads new posts from one WordPress job site."""

    def __init__(
        self,
        board: WordPressBoardSettings,
        *,
        client: httpx.Client | None = None,
        now: datetime | None = None,
    ) -> None:
        self.name = f"wordpress:{board.name}"
        self.min_interval_minutes = board.min_interval_minutes
        self._board = board
        self._client = client or httpx.Client(
            headers={"User-Agent": USER_AGENT}, timeout=20.0, follow_redirects=True
        )
        self._now = now  # injected in tests so "posted within N days" is predictable

    def _since(self, criteria: SearchCriteria) -> str:
        """Start of the window, in the site's clock format (local time, no timezone)."""
        current = self._now or datetime.now(UTC)
        start = current - timedelta(days=criteria.posted_within_days)
        return start.strftime("%Y-%m-%dT%H:%M:%S")

    def fetch(self, criteria: SearchCriteria) -> Iterator[JobPosting]:
        """Yield posts published within the search window, page by page.

        Keywords are ignored on purpose: the site's own search is weak, and the
        matcher decides relevance. An HTTP error ends this fetch but never raises.
        """
        base = self._board.url.rstrip("/")
        endpoint = f"{base}/wp-json/wp/v2/posts"
        since = self._since(criteria)
        total_pages = 1
        page = 1
        while page <= min(total_pages, self._board.max_pages):
            params: dict[str, str | int] = {
                "per_page": self._board.per_page,
                "page": page,
                "after": since,
                "_fields": "id,date,link,title,content",
            }
            try:
                response = self._client.get(endpoint, params=params)
            except httpx.HTTPError:
                log.exception("WordPress board %s unreachable", self._board.name)
                return
            if response.status_code == 400:  # WordPress answers 400 past the last page
                return
            if response.status_code >= 400:
                log.warning(
                    "WordPress board %s returned HTTP %d", self._board.name, response.status_code
                )
                return
            total_pages = int(response.headers.get("X-WP-TotalPages", "1") or 1)
            try:
                posts = response.json()
            except ValueError:
                log.warning("WordPress board %s returned invalid JSON", self._board.name)
                return
            for post in posts:
                posting = self._to_posting(post)
                if posting is not None:
                    yield posting
            page += 1

    def _to_posting(self, post: dict[str, object]) -> JobPosting | None:
        """Map one WordPress post to a JobPosting, or None if it has no usable content."""
        title_raw = post.get("title")
        content_raw = post.get("content")
        link = post.get("link")
        if not isinstance(title_raw, dict) or not isinstance(content_raw, dict):
            return None
        title = html.unescape(str(title_raw.get("rendered", ""))).strip()
        text = _post_text(str(content_raw.get("rendered", "")))
        if not title or not text:
            return None
        emails = find_emails(text)
        posted = post.get("date")
        return JobPosting(
            source=self.name,
            title=title,
            company=company_from_emails(emails),
            description=text,
            url=str(link) if link else None,
            emails=emails,
            date_posted=_parse_date(posted),
        )


def _parse_date(value: object) -> date | None:
    """WordPress dates look like 2026-12-13T07:46:50 (site local time, no timezone)."""
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value).date()
    except ValueError:
        return None
