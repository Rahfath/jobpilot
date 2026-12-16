"""Runs the stages in order. Each stage reads jobs in one status and writes the next,
so any stage can run alone (`jobpilot match`) or resume after a crash."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import numpy as np

from jobpilot.compose.writer import DraftWriter
from jobpilot.context import AppContext
from jobpilot.core.config import load_profile
from jobpilot.core.models import EmailDraft, JobPosting, JobRecord, JobStatus, SearchCriteria
from jobpilot.delivery.email_applier import SendReport
from jobpilot.export.excel import ExportResult, export_applications
from jobpilot.matching.cvterms import CvTerms, load_cv_terms, merge_terms
from jobpilot.matching.embedder import best_resume
from jobpilot.matching.resumes import ResumeVariant, load_resumes
from jobpilot.matching.scorer import MatchScorer
from jobpilot.processing.extract import enrich
from jobpilot.processing.filters import build_relevance, build_rules, first_rejection, skill_hits
from jobpilot.processing.normalize import build_dedupe_key, normalize_posting
from jobpilot.sources import build_sources
from jobpilot.sources.state import SourceState

log = logging.getLogger(__name__)

MAX_CV_KEYWORDS = 4  # extra searches added from your CV; each one is a request to every site


def _notify(callback: Callable[..., None], *args: object) -> None:
    """Call a live-progress callback, but never let a display error stop the pipeline."""
    try:
        callback(*args)
    except Exception:
        log.exception("Live progress callback failed")


# Result summaries returned by each stage, so the CLI can print them.


@dataclass(frozen=True)
class ScreenReport:
    """Result of the hard-filter stage."""

    screened: int  # passed the filters, now waiting for matching
    filtered_out: int  # rejected by a rule (reason stored on each job)


@dataclass(frozen=True)
class MatchReport:
    """Result of the matching stage."""

    pre_filtered: int  # dropped by the cheap embedding check
    llm_scored: int  # jobs the AI actually scored (costs money)
    matched: list[JobRecord]  # jobs that passed, best score first


@dataclass(frozen=True)
class DraftReport:
    """Result of the drafting stage."""

    drafted: int  # waiting for your review
    auto_approved: int  # approved automatically because the score was high enough
    failed: int


class Pipeline:
    """Orchestrates jobpilot stages around the repository.

    Stages in order: discover -> screen -> match -> draft -> send -> export.
    Each one reads jobs in one status and writes the next status.
    """

    def __init__(self, ctx: AppContext) -> None:
        self._ctx = ctx
        self._repo = ctx.repo
        self._terms: dict[str, CvTerms | None] = {}  # CV terms per profile, read once

    def cv_terms(self, profile_name: str) -> CvTerms | None:
        """What your CVs say (titles, skills, ...), or None if they cannot be read.

        Needs an uploaded CV and, the first time a CV is seen, the AI key. Any problem is
        logged and returns None, so searching and matching carry on without CV terms.
        """
        if profile_name not in self._terms:
            terms: CvTerms | None = None
            try:
                profile = load_profile(profile_name, self._ctx.settings.profiles_dir)
                found = load_cv_terms(
                    profile_name,
                    self._ctx.settings.profiles_dir,
                    profile,
                    lambda: self._ctx.llm,
                )
                terms = merge_terms(found)
            except Exception as exc:  # no CV yet, no AI key, network down: carry on
                log.warning("Could not read search terms from your CV: %s", exc)
            self._terms[profile_name] = terms
        return self._terms[profile_name]

    def discover(
        self,
        criteria: SearchCriteria,
        *,
        respect_intervals: bool = False,
        profile_name: str = "default",
    ) -> int:
        """Fetch postings from all configured sources, enrich, and store unseen ones.

        Returns how many new jobs were saved. Jobs are streamed, so they are not all held in memory.
        With respect_intervals=True (used by `watch`), a source that was fetched too recently is
        skipped until its min_interval_minutes has passed.
        """
        state = SourceState()
        criteria = self._with_cv_keywords(criteria, profile_name)

        def _stream() -> Iterator[JobPosting]:
            for source in build_sources(self._ctx.settings.sources):
                if respect_intervals and not state.is_due(source.name, source.min_interval_minutes):
                    wait = state.minutes_until_due(source.name, source.min_interval_minutes)
                    log.info("%s: not due yet, next fetch in about %d min", source.name, wait)
                    continue
                for posting in source.fetch(criteria):
                    yield enrich(normalize_posting(posting))
                # Recorded only after the fetch finishes, so a crash means it is retried next time.
                state.mark_fetched(source.name)

        return self._repo.add_new(_stream(), key_fn=build_dedupe_key)

    def _with_cv_keywords(self, criteria: SearchCriteria, profile_name: str) -> SearchCriteria:
        """Add the job titles found in your CV to the keywords you typed (if that is turned on)."""
        if not self._ctx.settings.search.use_cv_keywords:
            return criteria
        terms = self.cv_terms(profile_name)
        if terms is None:
            return criteria
        have = {keyword.casefold() for keyword in criteria.keywords}
        extra = [title for title in terms.titles if title.casefold() not in have]
        extra = extra[:MAX_CV_KEYWORDS]
        if not extra:
            return criteria
        log.info("Also searching for titles from your CV: %s", ", ".join(extra))
        return criteria.model_copy(update={"keywords": [*criteria.keywords, *extra]})

    def screen(self, criteria: SearchCriteria, *, profile_name: str = "default") -> ScreenReport:
        """Enrich NEW jobs and apply hard filter rules before any AI call. No AI cost here."""
        cfg = self._ctx.settings.filters
        recent = self._repo.companies_applied_since(days=cfg.skip_company_applied_within_days)
        terms = self.cv_terms(profile_name) if cfg.require_relevance else None
        relevance = build_relevance(
            [*criteria.keywords, *(terms.titles if terms else [])],
            terms.skills if terms else [],
        )
        rules = build_rules(cfg, criteria, recent, relevance)

        screened = 0
        filtered_out = 0
        for job in self._repo.list_by_status(JobStatus.NEW):
            enriched = enrich(job.posting)
            if enriched.emails != job.posting.emails or enriched.work_type != job.posting.work_type:
                self._repo.update_posting_enrichment(job.id, enriched)

            reason = first_rejection(enriched, rules)
            if reason:
                self._repo.set_status(job.id, JobStatus.FILTERED_OUT, reason=reason)
                filtered_out += 1
            else:
                self._repo.set_status(job.id, JobStatus.SCREENED)
                screened += 1
        return ScreenReport(screened=screened, filtered_out=filtered_out)

    def match(
        self,
        profile_name: str = "default",
        *,
        min_llm_score: int | None = None,
        on_match: Callable[[JobRecord], None] | None = None,
    ) -> MatchReport:
        """Pre-score SCREENED jobs with embeddings, then score the rest with the LLM.

        Step 1: embed each job and compare it with every CV. Jobs below
        embed_threshold are marked LOW_MATCH without an AI call.
        Step 2: the AI scores the remaining jobs, up to max_llm_calls_per_run.

        on_match is called right after each job is saved as MATCHED, so a caller (such as
        `watch`) can show it immediately instead of waiting for the whole stage to finish.
        """
        jobs = self._repo.list_by_status(JobStatus.SCREENED)
        if not jobs:
            return MatchReport(pre_filtered=0, llm_scored=0, matched=[])

        cfg = self._ctx.settings.matching
        score_threshold = min_llm_score if min_llm_score is not None else cfg.min_llm_score
        profile = load_profile(profile_name, self._ctx.settings.profiles_dir)
        variants = load_resumes(
            profile_name,
            self._ctx.settings.profiles_dir,
            profile,
            self._ctx.embedder,
        )

        resume_vectors = np.asarray([v.vector for v in variants], dtype=np.float32)
        job_texts = [f"{j.posting.title}\n{j.posting.description[:2000]}" for j in jobs]
        job_vectors = self._ctx.embedder.embed(job_texts)
        best_indices, best_scores = best_resume(job_vectors, resume_vectors)

        scorer = MatchScorer(self._ctx.llm)
        pre_filtered = 0
        llm_scored = 0
        matched_ids: list[int] = []

        # Free first pass: drop jobs whose CV similarity is too low, and note which CV skills
        # each remaining job mentions. Nothing here costs an AI call.
        terms = self.cv_terms(profile_name)
        skills = terms.skills if terms else []
        candidates: list[tuple[int, float, JobRecord, ResumeVariant]] = []
        for idx, job in enumerate(jobs):
            variant = variants[int(best_indices[idx])]
            sim = float(best_scores[idx])

            if sim < cfg.embed_threshold:
                self._repo.save_match_result(
                    job.id,
                    status=JobStatus.LOW_MATCH,
                    cv_variant=variant.name,
                    embed_score=sim,
                    reason=f"embed score {sim:.2f} < {cfg.embed_threshold:.2f}",
                )
                pre_filtered += 1
                continue
            hits = skill_hits(f"{job.posting.title} {job.posting.description}", skills)
            candidates.append((hits, sim, job, variant))

        # Spend the AI calls on the most promising jobs first: most CV skills mentioned, then
        # closest to your CV. When the per-run cap is reached, the rest wait for the next run.
        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)

        for _hits, sim, job, variant in candidates:
            if llm_scored >= cfg.max_llm_calls_per_run:
                log.info(
                    "Reached max_llm_calls_per_run (%d); remaining screened jobs left queued.",
                    cfg.max_llm_calls_per_run,
                )
                break

            try:
                verdict = scorer.score(job.posting, variant.text)
            except Exception as exc:
                log.exception("LLM scoring failed for job %d (%s)", job.id, job.posting.title)
                self._repo.set_status(job.id, JobStatus.FAILED, reason=f"LLM error: {exc}")
                continue

            llm_scored += 1
            is_match = verdict.decision == "apply" and verdict.score >= score_threshold
            new_status = JobStatus.MATCHED if is_match else JobStatus.LOW_MATCH
            self._repo.save_match_result(
                job.id,
                status=new_status,
                cv_variant=variant.name,
                embed_score=sim,
                match_result=verdict,
                reason=None if is_match else verdict.reason,
            )
            if is_match:
                matched_ids.append(job.id)
                if on_match is not None:
                    matched_now = job.model_copy(
                        update={
                            "status": JobStatus.MATCHED,
                            "cv_variant": variant.name,
                            "embed_score": sim,
                            "match_score": verdict.score,
                            "matched_skills": verdict.matched_skills,
                            "missing_skills": verdict.missing_skills,
                            "match_reason": verdict.reason,
                        }
                    )
                    _notify(on_match, matched_now)

        matched_records = [
            r for r in self._repo.list_by_status(JobStatus.MATCHED) if r.id in set(matched_ids)
        ]
        matched_records.sort(key=lambda r: r.match_score or 0, reverse=True)
        return MatchReport(
            pre_filtered=pre_filtered,
            llm_scored=llm_scored,
            matched=matched_records,
        )

    def draft(
        self,
        profile_name: str = "default",
        *,
        on_draft: Callable[[JobRecord, EmailDraft, bool], None] | None = None,
    ) -> DraftReport:
        """Generate email drafts for MATCHED jobs; auto-approve if score meets threshold.

        on_draft(job, draft, approved) is called right after each draft is saved, so a caller
        can show it live. `approved` is True when the score met the auto-approve threshold.
        """
        # Postings without an email stay MATCHED; they are handled by the portal flow instead.
        jobs = [j for j in self._repo.list_by_status(JobStatus.MATCHED) if j.posting.emails]
        if not jobs:
            return DraftReport(drafted=0, auto_approved=0, failed=0)

        profile = load_profile(profile_name, self._ctx.settings.profiles_dir)
        variants = load_resumes(
            profile_name,
            self._ctx.settings.profiles_dir,
            profile,
            self._ctx.embedder,
        )
        by_name = {v.name: v for v in variants}
        fallback = variants[0]

        writer = DraftWriter(self._ctx.llm)
        threshold = self._ctx.settings.sending.auto_approve_min_score
        drafted = 0
        auto_approved = 0
        failed = 0

        for job in jobs:
            variant = by_name.get(job.cv_variant or "", fallback)
            try:
                email_draft = writer.draft(job, profile, variant.text, variant.path)
            except Exception as exc:
                log.exception("Drafting failed for job %d (%s)", job.id, job.posting.title)
                self._repo.set_status(job.id, JobStatus.FAILED, reason=f"Draft error: {exc}")
                failed += 1
                continue

            approve = threshold is not None and (job.match_score or 0) >= threshold
            status = JobStatus.APPROVED if approve else JobStatus.DRAFTED
            self._repo.save_draft(job.id, email_draft, status=status)
            if approve:
                auto_approved += 1
            else:
                drafted += 1
            if on_draft is not None:
                _notify(on_draft, job, email_draft, approve)

        return DraftReport(drafted=drafted, auto_approved=auto_approved, failed=failed)

    def send(
        self,
        *,
        live: bool,
        max_count: int | None = None,
        stop_event: threading.Event | None = None,
        on_wait: Callable[[float], None] | None = None,
    ) -> SendReport:
        """Send approved applications, or preview them when live is False.

        stop_event lets the caller interrupt the wait between emails.
        """
        extra: dict[str, Any] = {}
        if stop_event is not None:
            extra["stop_event"] = stop_event
        if on_wait is not None:
            extra["on_wait"] = on_wait
        return self._ctx.applier.send_approved(live=live, max_count=max_count, **extra)

    def export(self) -> ExportResult:
        """Sync user edits from Excel and rebuild applications.xlsx."""
        return export_applications(self._repo, self._ctx.settings.export.xlsx_path)
