"""Unit tests for the WordPress REST source: paging, mapping, company inference and errors."""

from __future__ import annotations

from datetime import UTC, datetime

import httpx

from jobpilot.core.config import WordPressBoardSettings
from jobpilot.core.models import SearchCriteria
from jobpilot.sources.wordpress_source import WordPressSource, company_from_emails

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


def _post(post_id: int, title: str, content: str) -> dict[str, object]:
    return {
        "id": post_id,
        "date": "2026-12-13T07:46:50",
        "link": f"https://jobseeker.lk/job-{post_id}/",
        "title": {"rendered": title},
        "content": {"rendered": content},
    }


def _source(handler: httpx.MockTransport | None, max_pages: int = 3) -> WordPressSource:
    board = WordPressBoardSettings(
        name="jobseeker", url="https://jobseeker.lk", max_pages=max_pages
    )
    client = httpx.Client(transport=handler) if handler else None
    return WordPressSource(board, client=client, now=NOW)


def test_fetch_pages_until_total_pages_and_maps_posts() -> None:
    seen_pages: list[str] = []
    seen_after: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        page = request.url.params["page"]
        seen_pages.append(page)
        seen_after.append(request.url.params["after"])
        if page == "1":
            posts = [
                _post(1, "Senior &amp; Lead Accountant", "<p>Apply: careers@macktiles.com</p>"),
                _post(2, "Empty post", ""),  # no text, so it is skipped
            ]
            return httpx.Response(200, json=posts, headers={"X-WP-TotalPages": "2"})
        return httpx.Response(
            200,
            json=[_post(3, "Office Assistant", "<p>Send CV to hr@acme.lk</p>")],
            headers={"X-WP-TotalPages": "2"},
        )

    postings = list(_source(httpx.MockTransport(handler)).fetch(SearchCriteria(keywords=["x"])))

    assert seen_pages == ["1", "2"]  # stops at X-WP-TotalPages, never asks for page 3
    assert seen_after == ["2026-12-06T12:00:00", "2026-12-06T12:00:00"]  # 7-day window

    assert [p.title for p in postings] == ["Senior & Lead Accountant", "Office Assistant"]
    first = postings[0]
    assert first.source == "wordpress:jobseeker"
    assert first.url == "https://jobseeker.lk/job-1/"
    assert first.emails == ["careers@macktiles.com"]
    assert first.company == "Macktiles"
    assert str(first.date_posted) == "2026-12-13"
    assert "Apply: careers@macktiles.com" in first.description


def test_http_error_ends_the_fetch_without_raising() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500)

    assert list(_source(httpx.MockTransport(handler)).fetch(SearchCriteria(keywords=["x"]))) == []


def test_400_past_the_last_page_is_not_an_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params["page"] == "1":
            return httpx.Response(
                200,
                json=[_post(1, "Driver", "<p>x@acme.lk</p>")],
                headers={"X-WP-TotalPages": "5"},
            )
        return httpx.Response(400, json={"code": "rest_post_invalid_page_number"})

    postings = list(_source(httpx.MockTransport(handler)).fetch(SearchCriteria(keywords=["x"])))
    assert [p.title for p in postings] == ["Driver"]


def test_max_pages_limits_requests() -> None:
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.params["page"])
        return httpx.Response(
            200,
            json=[_post(int(request.url.params["page"]), "Job", "<p>hr@acme.lk</p>")],
            headers={"X-WP-TotalPages": "10"},
        )

    list(_source(httpx.MockTransport(handler), max_pages=2).fetch(SearchCriteria(keywords=["x"])))
    assert requests == ["1", "2"]


def test_invalid_json_is_logged_and_skipped() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    assert list(_source(httpx.MockTransport(handler)).fetch(SearchCriteria(keywords=["x"]))) == []


def test_company_from_emails() -> None:
    assert company_from_emails(["careers@macktiles.com"]) == "Macktiles"
    assert company_from_emails(["jobs@gmail.com", "hr@finez.lk"]) == "Finez"
    assert company_from_emails(["info@foo-bar.lk"]) == "Foo Bar"
    assert company_from_emails(["someone@gmail.com"]) == "Unknown company"
    assert company_from_emails([]) == "Unknown company"
