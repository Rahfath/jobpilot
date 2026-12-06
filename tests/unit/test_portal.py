"""Portal adapters and the semi-automatic applier, driven by a fake browser page."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path
from typing import Any

import pytest

from jobpilot.core.errors import PortalError
from jobpilot.core.models import JobPosting, JobRecord, JobStatus
from jobpilot.core.portals import detect_portal
from jobpilot.delivery.portal.applier import PortalApplier
from jobpilot.delivery.portal.base import PortalApplication
from jobpilot.delivery.portal.generic import GenericAdapter
from jobpilot.delivery.portal.greenhouse import GreenhouseAdapter
from jobpilot.delivery.portal.lever import LeverAdapter
from jobpilot.infra.db import create_session_factory
from jobpilot.infra.repository import JobRepository

APPLICATION = PortalApplication(
    name="Jane Q Doe",
    email="jane@example.com",
    phone="+974 1",
    linkedin="linkedin.com/in/jane",
    resume=Path("cv.pdf"),
    cover_note="Hello",
)


class FakePage:
    def __init__(self, present: set[str], fields: list[dict[str, str]] | None = None) -> None:
        self.present = present
        self.fields = fields or []
        self.filled: dict[str, str] = {}
        self.uploads: dict[str, str] = {}
        self.clicked: list[str] = []
        self.visited: list[str] = []

    def goto(self, url: str) -> None:
        self.visited.append(url)

    def fill(self, selector: str, value: str) -> None:
        self.filled[selector] = value

    def set_input_files(self, selector: str, files: str) -> None:
        self.uploads[selector] = files

    def click(self, selector: str) -> None:
        self.clicked.append(selector)

    def query_selector(self, selector: str) -> Any:
        return object() if selector in self.present else None

    def evaluate(self, expression: str) -> Any:
        return self.fields


def test_detect_portal() -> None:
    assert detect_portal("https://boards.greenhouse.io/acme/jobs/1") == "greenhouse"
    assert detect_portal("https://job-boards.greenhouse.io/acme/jobs/1") == "greenhouse"
    assert detect_portal("https://jobs.lever.co/acme/abc") == "lever"
    assert detect_portal("https://notlever.co/x") is None
    assert detect_portal(None) is None


def test_greenhouse_fill_and_submit() -> None:
    page = FakePage({"#first_name", "#last_name", "#email", "input[type='file']", "#submit_app"})
    adapter = GreenhouseAdapter()
    adapter.fill(page, APPLICATION)
    assert page.filled == {
        "#first_name": "Jane",
        "#last_name": "Q Doe",
        "#email": "jane@example.com",
    }
    assert page.uploads == {"input[type='file']": "cv.pdf"}
    adapter.submit(page)
    assert page.clicked == ["#submit_app"]


def test_lever_apply_url_and_fill() -> None:
    adapter = LeverAdapter()
    assert adapter.apply_url("https://jobs.lever.co/acme/123?lever-source=x") == (
        "https://jobs.lever.co/acme/123/apply"
    )
    assert adapter.apply_url("https://jobs.lever.co/acme/123/apply") == (
        "https://jobs.lever.co/acme/123/apply"
    )
    page = FakePage({"input[name='name']", "textarea[name='comments']", "#btn-submit"})
    adapter.fill(page, APPLICATION)
    assert page.filled == {"input[name='name']": "Jane Q Doe", "textarea[name='comments']": "Hello"}


def test_submit_without_button_raises() -> None:
    with pytest.raises(PortalError):
        LeverAdapter().submit(FakePage(set()))


def test_generic_adapter_ignores_invented_selectors() -> None:
    from pydantic import BaseModel

    class _LLM:
        def structured(self, *, schema: type[BaseModel], **_k: object) -> BaseModel:
            return schema.model_validate(
                {
                    "fills": [
                        {"selector": "#email", "value": "jane@example.com"},
                        {"selector": "#evil", "value": "x"},
                        {"selector": "#email2", "value": "  "},
                    ]
                }
            )

    page = FakePage(
        {"input[type='file']", "button[type='submit']"},
        fields=[
            {"selector": "#email", "label": "Email", "type": "email"},
            {"selector": "#email2", "label": "Confirm", "type": "email"},
        ],
    )
    adapter = GenericAdapter(_LLM())  # type: ignore[arg-type]
    adapter.fill(page, APPLICATION)
    assert page.filled == {"#email": "jane@example.com"}
    assert page.uploads == {"input[type='file']": "cv.pdf"}
    adapter.submit(page)
    assert page.clicked == ["button[type='submit']"]


def _repo_with_job(tmp_path: Path, url: str) -> tuple[JobRepository, JobRecord]:
    repo = JobRepository(create_session_factory(f"sqlite:///{tmp_path / 'db.sqlite'}"))
    repo.add_if_new(JobPosting(source="t", title="Dev", company="Acme", description="d", url=url))
    return repo, repo.list_by_status(JobStatus.NEW)[0]


def _applier(repo: JobRepository, page: FakePage, decision: str) -> PortalApplier:
    @contextmanager
    def open_page(_site: str):  # type: ignore[no-untyped-def]
        yield page

    return PortalApplier([GreenhouseAdapter()], repo, open_page, lambda _job: decision)


@pytest.mark.parametrize(
    ("decision", "status", "clicked"),
    [
        ("submit", JobStatus.APPLIED, ["#submit_app"]),
        ("skip", JobStatus.SKIPPED, []),
        ("quit", JobStatus.NEW, []),
    ],
)
def test_applier_decisions(
    tmp_path: Path, decision: str, status: JobStatus, clicked: list[str]
) -> None:
    repo, job = _repo_with_job(tmp_path, "https://boards.greenhouse.io/acme/jobs/1")
    page = FakePage({"#submit_app"})
    report = _applier(repo, page, decision).apply([job], lambda _j: APPLICATION)
    assert repo.count_by_status() == {status: 1}
    assert page.clicked == clicked
    assert page.visited == ["https://boards.greenhouse.io/acme/jobs/1"]
    assert report.applied == (decision == "submit")


def test_applier_failure_is_contained_and_unsupported_counted(tmp_path: Path) -> None:
    repo, job = _repo_with_job(tmp_path, "https://boards.greenhouse.io/acme/jobs/1")
    report = _applier(repo, FakePage(set()), "submit").apply([job], lambda _j: APPLICATION)
    assert report.failed == 1  # no submit button
    assert repo.count_by_status() == {JobStatus.FAILED: 1}

    other_dir = tmp_path / "other"
    other_dir.mkdir()
    repo2, other = _repo_with_job(other_dir, "https://example.com/j")
    report2 = _applier(repo2, FakePage(set()), "submit").apply([other], lambda _j: APPLICATION)
    assert report2.unsupported == 1
