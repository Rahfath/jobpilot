"""End-to-end pipeline test: saved postings -> applied rows, with no network."""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from jobpilot.context import AppContext
from jobpilot.core.config import load_settings
from jobpilot.core.models import EmailDraft, JobStatus, MatchResult, SearchCriteria
from jobpilot.pipeline.runner import Pipeline

FIXTURES = Path(__file__).parent.parent / "fixtures"


class _FakeEmbedder:
    model_name = "fake"

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.ones((len(texts), 2), dtype=np.float32)


class _FakeLLM:
    def structured(self, **_kwargs: object) -> MatchResult:
        return MatchResult(score=90, decision="apply", reason="Strong fit")

    def text(self, **_kwargs: object) -> str:
        return "I would love to contribute to this role."


def test_saved_postings_flow_to_applied(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    # These tests script the AI answers one by one, so keep the CV-reading step out of them.
    monkeypatch.setenv("JOBPILOT_SEARCH__USE_CV_KEYWORDS", "false")
    monkeypatch.setenv("JOBPILOT_FILTERS__REQUIRE_RELEVANCE", "false")
    profile_dir = tmp_path / "profiles" / "default"
    profile_dir.mkdir(parents=True)
    (profile_dir / "profile.yaml").write_text(
        "name: Jane Doe\nresumes:\n  it: cv_it.pdf\n", encoding="utf-8"
    )
    (profile_dir / "cv_it.pdf").write_bytes(b"%PDF-1.4")
    (tmp_path / "config.yaml").write_text(
        "filters:\n  allow_portal_jobs: true\n"
        "sending:\n  auto_approve_min_score: 80\n  delay_seconds: [0, 0]\n",
        encoding="utf-8",
    )

    frame = pd.DataFrame(json.loads((FIXTURES / "postings.json").read_text(encoding="utf-8")))
    monkeypatch.setattr("jobpilot.sources.jobspy_source.scrape_jobs", lambda **_k: frame)
    monkeypatch.setattr("jobpilot.matching.resumes.extract_pdf_text", lambda _p: "Python CV text")

    sent: list[EmailDraft] = []

    class _FakeSmtp:
        def send(self, draft: EmailDraft) -> None:
            sent.append(draft)

    class _FakeMailer:
        def __init__(self, _cfg: object) -> None:
            pass

        @contextmanager
        def session(self):  # type: ignore[no-untyped-def]
            yield _FakeSmtp()

    monkeypatch.setattr(
        "jobpilot.context.AppContext.embedder", property(lambda _s: _FakeEmbedder())
    )
    monkeypatch.setattr("jobpilot.context.AppContext.llm", property(lambda _s: _FakeLLM()))
    monkeypatch.setattr("jobpilot.infra.mailer.Mailer", _FakeMailer)

    ctx = AppContext(load_settings(tmp_path / "config.yaml", env_file=None))
    pipeline = Pipeline(ctx)
    criteria = SearchCriteria(keywords=["developer"])

    assert pipeline.discover(criteria) == 5  # the duplicate posting is dropped
    assert pipeline.discover(criteria) == 0  # a second run adds nothing

    screen = pipeline.screen(criteria)
    assert (screen.screened, screen.filtered_out) == (3, 2)  # intern + no-email rejected

    live_matches: list[str] = []
    match = pipeline.match(on_match=lambda job: live_matches.append(job.posting.company))
    assert len(match.matched) == 3
    assert len(live_matches) == 3  # each match was announced as it was found

    live_drafts: list[tuple[str, bool]] = []
    draft = pipeline.draft(
        on_draft=lambda job, email, approved: live_drafts.append((email.to, approved))
    )
    assert (draft.auto_approved, draft.failed) == (2, 0)  # the portal-only job is not drafted
    assert sorted(to for to, _ in live_drafts) == ["careers@acme.example", "hr@globex.example"]
    assert all(approved for _, approved in live_drafts)  # auto-approve threshold was met

    report = pipeline.send(live=True)
    assert report.sent == 2
    assert sorted(d.to for d in sent) == ["careers@acme.example", "hr@globex.example"]

    counts = ctx.repo.count_by_status()
    assert counts[JobStatus.APPLIED] == 2
    assert counts[JobStatus.MATCHED] == 1  # Hooli waits for `jobpilot portal`
    assert pipeline.export().path.is_file()
