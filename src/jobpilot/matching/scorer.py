"""Second-pass matching: the LLM reads the full posting and the CV variant the embedder picked."""

from __future__ import annotations

from jobpilot.core.models import JobPosting, MatchResult
from jobpilot.infra.llm import LLMClient

# Instructions sent to the AI. They ask for a score, a decision and a short reason.
SYSTEM_PROMPT = """You screen job postings for one candidate.
Judge only from the CV and the posting. Never assume experience the CV does not show.
score: 0-100 fit. decision: "apply" only if the candidate meets most must-have requirements.
reason: one or two sentences."""

MAX_POSTING_CHARS = 6_000  # the tail of long postings is mostly boilerplate; this caps cost


class MatchScorer:
    """Scores a posting against a candidate's CV using structured LLM output."""

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm

    def score(self, job: JobPosting, resume_text: str) -> MatchResult:
        """Ask the AI to score one job. Returns a validated MatchResult."""
        user_prompt = (
            f"CANDIDATE CV:\n{resume_text}\n\n"
            f"JOB POSTING\nTitle: {job.title}\nCompany: {job.company}\n"
            f"Location: {job.location or 'not stated'}\n\n{job.description[:MAX_POSTING_CHARS]}"
        )
        return self._llm.structured(system=SYSTEM_PROMPT, user=user_prompt, schema=MatchResult)
