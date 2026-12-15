"""Unit tests for resume caching, embedder similarity, LLM retry, and match pipeline."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from typer.testing import CliRunner

from jobpilot.cli.app import app
from jobpilot.core.config import LLMSettings, load_settings
from jobpilot.core.models import CandidateProfile, JobPosting, JobStatus
from jobpilot.infra.db import create_session_factory
from jobpilot.infra.llm import LLMClient
from jobpilot.infra.repository import JobRepository
from jobpilot.matching.embedder import best_resume
from jobpilot.matching.resumes import load_resumes
from jobpilot.matching.scorer import MatchScorer

runner = CliRunner()


class _FakeEmbedder:
    model_name = "fake-embed"

    def __init__(self) -> None:
        self.calls: int = 0

    def embed(self, texts: list[str]) -> np.ndarray:
        self.calls += 1
        out: list[list[float]] = []
        for text in texts:
            lower = text.lower()
            if "python" in lower or "backend" in lower:
                out.append([1.0, 0.0])
            else:
                out.append([0.0, 1.0])
        return np.asarray(out, dtype=np.float32)


def test_best_resume_picks_highest_cosine_similarity() -> None:
    job_vecs = np.asarray([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    resume_vecs = np.asarray([[0.2, 0.98], [0.99, 0.14]], dtype=np.float32)
    indices, scores = best_resume(job_vecs, resume_vecs)
    assert list(indices) == [1, 0]
    assert float(scores[0]) > 0.9


def test_load_resumes_caches_until_pdf_changes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile_dir = tmp_path / "profiles" / "default"
    profile_dir.mkdir(parents=True)
    pdf = profile_dir / "cv_it.pdf"
    pdf.write_bytes(b"pdf-v1")

    monkeypatch.setattr(
        "jobpilot.matching.resumes.extract_pdf_text",
        lambda path: f"Python backend CV ({path.read_bytes().decode()})",
    )

    embedder = _FakeEmbedder()
    profile = CandidateProfile(name="Jane", resumes={"it": Path("cv_it.pdf")})

    first = load_resumes(
        "default",
        tmp_path / "profiles",
        profile,
        embedder,  # type: ignore[arg-type]
        cache_dir=tmp_path / "cache",
    )
    assert len(first) == 1
    assert embedder.calls == 1

    # Second call with unchanged PDF hits cache
    second = load_resumes(
        "default",
        tmp_path / "profiles",
        profile,
        embedder,  # type: ignore[arg-type]
        cache_dir=tmp_path / "cache",
    )
    assert second[0].text == first[0].text
    assert embedder.calls == 1

    # Changing PDF invalidates cache and re-embeds
    pdf.write_bytes(b"pdf-v2")
    third = load_resumes(
        "default",
        tmp_path / "profiles",
        profile,
        embedder,  # type: ignore[arg-type]
        cache_dir=tmp_path / "cache",
    )
    assert "pdf-v2" in third[0].text
    assert embedder.calls == 2


def test_llm_scorer_retries_on_malformed_json() -> None:
    responses = iter(
        [
            "not valid json",
            '```json\n{"score": 88, "decision": "apply", "matched_skills": ["Python"], '
            '"missing_skills": ["Docker"], "reason": "Strong Python fit."}\n```',
        ]
    )

    class _FakeCompletions:
        def create(self, **_kwargs: object) -> object:
            return SimpleNamespace(
                choices=[SimpleNamespace(message=SimpleNamespace(content=next(responses)))]
            )

    client = LLMClient(LLMSettings())
    client._client = SimpleNamespace(chat=SimpleNamespace(completions=_FakeCompletions()))  # type: ignore[assignment]

    scorer = MatchScorer(client)
    job = JobPosting(
        source="jobspy:indeed",
        title="Python Developer",
        company="Acme",
        description="Looking for Python backend engineer.",
    )
    result = scorer.score(job, "5 years Python experience")
    assert result.score == 88
    assert result.decision == "apply"
    assert result.missing_skills == ["Docker"]


def test_match_and_status_cli_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    # These tests script the AI answers one by one, so keep the CV-reading step out of them.
    monkeypatch.setenv("JOBPILOT_SEARCH__USE_CV_KEYWORDS", "false")
    monkeypatch.setenv("JOBPILOT_FILTERS__REQUIRE_RELEVANCE", "false")
    assert runner.invoke(app, ["init"]).exit_code == 0

    profile_dir = tmp_path / "profiles" / "default"
    (profile_dir / "profile.yaml").write_text(
        "name: Jane\nresumes:\n  it: cv_it.pdf\n",
        encoding="utf-8",
    )
    (profile_dir / "cv_it.pdf").write_bytes(b"cv-bytes")

    settings = load_settings()
    repo = JobRepository(create_session_factory(settings.database_url))
    repo.add_new(
        [
            JobPosting(
                source="jobspy:indeed",
                title="Python Backend Engineer",
                company="Good Co",
                description="Remote role. Send CV to hr@good.example",
            ),
            JobPosting(
                source="jobspy:indeed",
                title="Senior Chef",
                company="Kitchen Co",
                description="Remote role. Send CV to hr@kitchen.example",
            ),
            JobPosting(
                source="jobspy:indeed",
                title="Portal Only Role",
                company="NoEmail Co",
                description="Apply via website only.",
            ),
        ]
    )

    monkeypatch.setattr(
        "jobpilot.matching.resumes.extract_pdf_text",
        lambda _p: "Python backend developer",
    )
    monkeypatch.setattr(
        "jobpilot.context.AppContext.embedder", property(lambda _s: _FakeEmbedder())
    )

    class _FakeLLM:
        def structured(self, **_kwargs: object) -> object:
            from jobpilot.core.models import MatchResult

            return MatchResult(
                score=91,
                decision="apply",
                matched_skills=["Python"],
                missing_skills=["Kubernetes"],
                reason="Strong backend match.",
            )

    monkeypatch.setattr("jobpilot.context.AppContext.llm", property(lambda _s: _FakeLLM()))

    match_res = runner.invoke(app, ["match"])
    assert match_res.exit_code == 0, match_res.output
    assert "Python Backend Engineer" in match_res.output
    assert "Kubernetes" in match_res.output

    status_res = runner.invoke(app, ["status"])
    assert status_res.exit_code == 0, status_res.output
    assert "filtered_out" in status_res.output
    assert "no apply email" in status_res.output
    assert "low_match" in status_res.output
    assert "matched" in status_res.output
    assert repo.count_by_status() == {
        JobStatus.FILTERED_OUT: 1,
        JobStatus.LOW_MATCH: 1,
        JobStatus.MATCHED: 1,
    }
