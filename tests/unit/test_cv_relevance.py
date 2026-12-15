"""CV terms, the relevance filter, CV-based keywords, best-first AI scoring and the funnel."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from jobpilot.context import AppContext
from jobpilot.core.config import FilterSettings, MatchingSettings, Settings
from jobpilot.core.errors import ProfileError
from jobpilot.core.models import (
    CandidateProfile,
    JobPosting,
    JobStatus,
    MatchResult,
    SearchCriteria,
)
from jobpilot.matching.cvterms import CvTerms, load_cv_terms, merge_terms
from jobpilot.matching.resumes import ResumeVariant
from jobpilot.pipeline.runner import MAX_CV_KEYWORDS, Pipeline
from jobpilot.processing.filters import (
    build_relevance,
    build_rules,
    distinctive_words,
    first_rejection,
    has_term,
)
from jobpilot.processing.normalize import build_dedupe_key

# ---- CV terms and their cache ------------------------------------------------------------


def _profile(tmp_path: Path) -> tuple[Path, CandidateProfile]:
    profiles_dir = tmp_path / "profiles"
    folder = profiles_dir / "default"
    folder.mkdir(parents=True)
    (folder / "web.pdf").write_bytes(b"%PDF-1.4 web")
    (folder / "marketing.pdf").write_bytes(b"%PDF-1.4 marketing")
    profile = CandidateProfile(
        name="Jane", resumes={"web": Path("web.pdf"), "marketing": Path("marketing.pdf")}
    )
    return profiles_dir, profile


class _TermsLlm:
    def __init__(self) -> None:
        self.calls = 0

    def structured(self, *, system: str, user: str, schema: Any) -> CvTerms:
        self.calls += 1
        if "marketing" in user:
            return CvTerms(titles=["Digital Marketer"], skills=["SEO"], level="junior")
        return CvTerms(
            titles=["web developer", " Web Developer ", "QA engineer"],
            skills=["Python", "python", "React"],
            years_experience=3,
            level="mid",
        )


def test_cv_terms_are_read_once_and_cached_by_file_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    profiles_dir, profile = _profile(tmp_path)
    monkeypatch.setattr(
        "jobpilot.matching.cvterms.extract_pdf_text",
        lambda path: "marketing cv" if "marketing" in path.name else "web cv",
    )
    llm = _TermsLlm()
    cache = tmp_path / "cache"

    first = load_cv_terms("default", profiles_dir, profile, lambda: llm, cache_dir=cache)  # type: ignore[arg-type,return-value]
    assert llm.calls == 2
    assert first["web"].titles == ["web developer", "QA engineer"]  # repeats removed
    assert first["web"].skills == ["Python", "React"]

    # Second load: everything comes from the cache, so the AI is not even created.
    def no_llm() -> Any:
        raise AssertionError("the AI must not be needed for a cached CV")

    again = load_cv_terms("default", profiles_dir, profile, no_llm, cache_dir=cache)
    assert again == first

    # Changing one PDF reads only that CV again.
    (profiles_dir / "default" / "web.pdf").write_bytes(b"%PDF-1.4 web changed")
    load_cv_terms("default", profiles_dir, profile, lambda: llm, cache_dir=cache)  # type: ignore[arg-type,return-value]
    assert llm.calls == 3

    merged = merge_terms(first)
    assert merged.titles == ["web developer", "QA engineer", "Digital Marketer"]
    assert merged.skills == ["Python", "React", "SEO"]
    assert (merged.years_experience, merged.level) == (3, "mid")


def test_cv_terms_need_a_cv(tmp_path: Path) -> None:
    with pytest.raises(ProfileError, match="No resumes"):
        load_cv_terms("default", tmp_path, CandidateProfile(name="Jane"), lambda: None)  # type: ignore[arg-type,return-value]


# ---- relevance filter --------------------------------------------------------------------


def test_distinctive_words_skip_generic_ones() -> None:
    words = distinctive_words(["full stack developer", "node.js developer", "software engineer"])
    assert words == {"stack", "developer", "node.js", "software"}
    assert "engineer" not in words and "full" not in words


def test_has_term_matches_whole_words_only() -> None:
    assert has_term("We use Node.js and C++ daily", "node.js")
    assert has_term("We use Node.js and C++ daily", "c++")
    assert has_term("Experience with REST APIs", "rest")
    assert not has_term("Forest management", "rest")  # not inside another word
    assert not has_term("anything", "  ")


def _job(title: str, description: str = "Send CV to hr@acme.com") -> JobPosting:
    return JobPosting(
        source="t", title=title, company="Acme", description=description, emails=["hr@acme.com"]
    )


def test_relevance_rule_keeps_related_jobs_and_drops_unrelated_ones() -> None:
    criteria = SearchCriteria(keywords=["node.js developer", "software engineer"])
    relevance = build_relevance(criteria.keywords, ["Python", "TypeScript"])
    rules = build_rules(FilterSettings(), criteria, set(), relevance)
    reason = "not related to your keywords or CV skills"

    assert first_rejection(_job("Senior Node.js Developer"), rules) is None  # title word
    assert first_rejection(_job("Associate Software Engineer"), rules) is None  # "software"
    # No title match, but the text mentions a CV skill.
    assert first_rejection(_job("Systems Role", "hr@acme.com We use Python daily"), rules) is None
    # "Engineer" alone is too generic to count, and no skill is mentioned.
    assert first_rejection(_job("Electrical Engineer"), rules) == reason
    assert first_rejection(_job("Ayurvedic Doctor"), rules) == reason

    # Turned off, or nothing to compare against: the rule does nothing.
    off = build_rules(FilterSettings(require_relevance=False), criteria, set(), relevance)
    assert first_rejection(_job("Ayurvedic Doctor"), off) is None
    assert build_relevance([], []) is None
    assert (
        first_rejection(_job("Ayurvedic Doctor"), build_rules(FilterSettings(), criteria, set()))
        is None
    )


def test_min_skill_hits_raises_the_bar_for_text_matches() -> None:
    criteria = SearchCriteria(keywords=["node.js developer"])
    relevance = build_relevance(criteria.keywords, ["Python", "Django", "React"])
    rules = build_rules(FilterSettings(min_skill_hits=2), criteria, set(), relevance)
    assert first_rejection(_job("Systems Role", "hr@acme.com Python only"), rules) is not None
    assert first_rejection(_job("Systems Role", "hr@acme.com Python and Django"), rules) is None


# ---- pipeline: CV keywords, screening, best-first scoring, funnel -------------------------


def _settings(tmp_path: Path, **kwargs: Any) -> Settings:
    (tmp_path / "data").mkdir(exist_ok=True)
    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{(tmp_path / 'data' / 'jobpilot.db').as_posix()}",
        profiles_dir=tmp_path / "profiles",
        **kwargs,
    )


def _pipeline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, terms: CvTerms | None, **kwargs: Any
) -> tuple[Pipeline, AppContext]:
    ctx = AppContext(_settings(tmp_path, **kwargs))
    if terms is None:

        def broken(*_a: object, **_k: object) -> Any:
            raise ProfileError("no CV")

        monkeypatch.setattr("jobpilot.pipeline.runner.load_cv_terms", broken)
    else:
        monkeypatch.setattr(
            "jobpilot.pipeline.runner.load_cv_terms", lambda *_a, **_k: {"default": terms}
        )
    monkeypatch.setattr(
        "jobpilot.pipeline.runner.load_profile", lambda *_a, **_k: CandidateProfile(name="Jane")
    )
    return Pipeline(ctx), ctx


def test_cv_titles_are_added_to_the_search_keywords(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terms = CvTerms(titles=["Web Developer", "QA engineer", "a1", "a2", "a3", "a4", "a5"])
    pipeline, _ = _pipeline(tmp_path, monkeypatch, terms)
    criteria = SearchCriteria(keywords=["web developer", "python"])

    result = pipeline._with_cv_keywords(criteria, "default")  # noqa: SLF001
    # "Web Developer" repeats a typed keyword, so it is not added twice; the rest is capped.
    assert result.keywords == ["web developer", "python", "QA engineer", "a1", "a2", "a3"]
    assert len(result.keywords) - 2 == MAX_CV_KEYWORDS

    # Switched off, or the CV cannot be read: the typed keywords are used as they are.
    off_pipeline, _ = _pipeline(tmp_path, monkeypatch, terms)
    off_pipeline._ctx.settings.search.use_cv_keywords = False  # noqa: SLF001
    assert off_pipeline._with_cv_keywords(criteria, "default") == criteria  # noqa: SLF001
    broken_pipeline, _ = _pipeline(tmp_path, monkeypatch, None)
    assert broken_pipeline._with_cv_keywords(criteria, "default") == criteria  # noqa: SLF001


def _add(ctx: AppContext, *postings: JobPosting) -> None:
    ctx.repo.add_new(list(postings), key_fn=build_dedupe_key)


def test_screen_filters_out_jobs_unrelated_to_keywords_and_cv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terms = CvTerms(titles=["web developer"], skills=["Django"])
    pipeline, ctx = _pipeline(tmp_path, monkeypatch, terms)
    _add(
        ctx,
        _job("Web Developer"),
        _job("Systems Role", "hr@acme.com We use Django"),
        _job("Ayurvedic Doctor"),
    )

    report = pipeline.screen(SearchCriteria(keywords=["web developer"]))

    assert (report.screened, report.filtered_out) == (2, 1)
    rejected = ctx.repo.list_by_status(JobStatus.FILTERED_OUT)[0]
    assert rejected.posting.title == "Ayurvedic Doctor"
    assert rejected.status_reason == "not related to your keywords or CV skills"


class _Embedder:
    model_name = "stub"

    def embed(self, texts: list[str]) -> Any:
        vectors = np.ones((len(texts), 2), dtype=np.float32)
        return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


class _Llm:
    def __init__(self) -> None:
        self.prompts: list[str] = []

    def structured(self, *, system: str, user: str, schema: Any) -> MatchResult:
        self.prompts.append(user)
        return MatchResult(score=90, decision="apply", reason="good fit")


def test_ai_calls_go_to_the_jobs_that_mention_most_cv_skills_first(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    terms = CvTerms(titles=["web developer"], skills=["Django", "React", "Docker"])
    pipeline, ctx = _pipeline(
        tmp_path,
        monkeypatch,
        terms,
        matching=MatchingSettings(max_llm_calls_per_run=1),  # only one paid call this run
    )
    variant = ResumeVariant(
        name="it",
        path=Path("cv.pdf"),
        text="cv text",
        vector=np.array([0.7, 0.7], dtype=np.float32),
    )
    monkeypatch.setattr("jobpilot.pipeline.runner.load_resumes", lambda *_a, **_k: [variant])
    llm = _Llm()
    ctx.embedder = _Embedder()  # type: ignore[misc]
    ctx.llm = llm  # type: ignore[misc]

    # Saved first, but mentions no CV skill: it must not get the single AI call.
    _add(
        ctx,
        _job("Plain Role", "hr@acme.com generic text"),
        _job("Django Role", "hr@acme.com Django, React and Docker daily"),
    )
    for job in ctx.repo.list_by_status(JobStatus.NEW):
        ctx.repo.set_status(job.id, JobStatus.SCREENED)

    report = pipeline.match()

    assert report.llm_scored == 1
    assert "Django Role" in llm.prompts[0]
    assert [job.posting.title for job in report.matched] == ["Django Role"]
    # The job that did not get a call is left queued for the next run.
    assert [job.posting.title for job in ctx.repo.list_by_status(JobStatus.SCREENED)] == [
        "Plain Role"
    ]


def test_funnel_counts_show_where_jobs_and_ai_calls_went(tmp_path: Path) -> None:
    ctx = AppContext(_settings(tmp_path))
    titles = ["a", "b", "c", "d", "e", "f"]
    _add(ctx, *[_job(title) for title in titles])
    jobs = ctx.repo.list_by_status(JobStatus.NEW)
    ctx.repo.set_status(jobs[0].id, JobStatus.FILTERED_OUT, reason="x")
    ctx.repo.save_match_result(
        jobs[1].id, status=JobStatus.LOW_MATCH, cv_variant="it", embed_score=0.3, reason="low"
    )
    verdict = MatchResult(score=20, decision="skip", reason="weak")
    ctx.repo.save_match_result(
        jobs[2].id,
        status=JobStatus.LOW_MATCH,
        cv_variant="it",
        embed_score=0.7,
        match_result=verdict,
        reason="weak",
    )
    good = MatchResult(score=90, decision="apply", reason="good")
    ctx.repo.save_match_result(
        jobs[3].id, status=JobStatus.MATCHED, cv_variant="it", embed_score=0.8, match_result=good
    )
    # jobs[4] and jobs[5] are still new

    assert ctx.repo.funnel_counts() == {
        "found": 6,
        "filtered_out": 1,
        "similarity_dropped": 1,
        "ai_scored": 2,
        "matched": 1,
        "waiting": 2,
    }
