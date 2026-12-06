"""HtmlSource: selectors, relative links, error isolation, via a mocked HTTP transport."""

from __future__ import annotations

import httpx

from jobpilot.core.config import HtmlBoardSettings
from jobpilot.core.models import SearchCriteria
from jobpilot.sources.html_source import HtmlSource

LISTING = """
<div class="card"><h2>Web Developer</h2><span class="co">Acme</span>
  <span class="loc">Doha</span><a class="go" href="/jobs/1">view</a>
  <p class="d">Send CV to hr@acme.example</p></div>
<div class="card"><h2></h2></div>
<div class="card"><h2>Designer</h2><a class="go" href="https://other.example/2">view</a></div>
"""


def _board(**extra: object) -> HtmlBoardSettings:
    return HtmlBoardSettings(
        name="demo",
        url="https://board.example/search?q={keyword}",
        item=".card",
        title="h2",
        company=".co",
        location=".loc",
        link="a.go",
        description=".d",
        delay_seconds=0,
        **extra,  # type: ignore[arg-type]
    )


def _client(handler: httpx.MockTransport) -> httpx.Client:
    return httpx.Client(transport=handler)


def test_parses_cards_and_resolves_links() -> None:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, text=LISTING)

    source = HtmlSource(_board(), client=_client(httpx.MockTransport(handler)))
    jobs = list(source.fetch(SearchCriteria(keywords=["web dev"])))

    assert seen == ["https://board.example/search?q=web+dev"]
    assert [j.title for j in jobs] == ["Web Developer", "Designer"]  # empty-title card skipped
    assert jobs[0].url == "https://board.example/jobs/1"
    assert jobs[0].company == "Acme"
    assert jobs[0].description == "Send CV to hr@acme.example"
    assert jobs[1].company == "Unknown company"
    assert jobs[1].url == "https://other.example/2"
    assert jobs[0].source == "html:demo"


def test_one_failing_keyword_does_not_stop_the_rest() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if "bad" in str(request.url):
            return httpx.Response(503)
        return httpx.Response(200, text=LISTING)

    source = HtmlSource(_board(), client=_client(httpx.MockTransport(handler)))
    jobs = list(source.fetch(SearchCriteria(keywords=["bad", "good"])))
    assert len(jobs) == 2


def test_fetch_details_reads_posting_page() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/jobs/1":
            return httpx.Response(200, text="<body>Full text. Apply: boss@acme.example</body>")
        return httpx.Response(200, text=LISTING)

    source = HtmlSource(
        _board(fetch_details=True, base_url="https://board.example"),
        client=_client(httpx.MockTransport(handler)),
    )
    first = next(iter(source.fetch(SearchCriteria(keywords=["x"]))))
    assert "boss@acme.example" in first.description
