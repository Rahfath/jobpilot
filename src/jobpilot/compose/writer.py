"""Builds tailored EmailDrafts: LLM writes <=150 words; Jinja2 adds greeting and signature."""

from __future__ import annotations

import re
from pathlib import Path

from jinja2 import Environment, PackageLoader, select_autoescape

from jobpilot.core.models import CandidateProfile, EmailDraft, JobRecord
from jobpilot.infra.llm import LLMClient

SYSTEM_PROMPT = """You write concise job application email bodies for one candidate.
Rules:
1. Write at most 150 words.
2. Judge only from the CV; NEVER invent skills, roles, or years of experience.
3. NEVER state a salary number or range. If asked, say you are open to discussion.
4. Explicitly name the role title and the company name.
5. Output ONLY the body paragraphs—no greeting (e.g. "Dear ...") and no sign-off/signature."""

_SALARY_PATTERN = re.compile(
    r"(?:[$€£¥₹]\s*\d[\d,]*(?:\.\d+)?\s*[kKmM]?)"
    r"|(?:\b(?:USD|EUR|GBP|QAR|AED|SAR|INR|CAD|AUD)\s*\d[\d,]*(?:\.\d+)?\s*[kKmM]?)"
    r"|(?:\b\d[\d,]*(?:\.\d+)?\s*[kKmM]?\s*(?:USD|EUR|GBP|QAR|AED|SAR|INR|per\s+(?:year|month|annum|hour)))"
    r"|(?:\b\d{2,3}k\b)",
    re.IGNORECASE,
)


def contains_salary_figure(text: str) -> bool:
    """Return True if text appears to state a numeric salary figure."""
    return bool(_SALARY_PATTERN.search(text))


class DraftWriter:
    """Generates tailored email drafts using an LLM and a Jinja2 template."""

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm
        env = Environment(
            loader=PackageLoader("jobpilot.compose", "templates"),
            autoescape=select_autoescape(enabled_extensions=()),
            trim_blocks=True,
            lstrip_blocks=True,
        )
        self._template = env.get_template("application_email.j2")

    def draft(
        self,
        job: JobRecord,
        profile: CandidateProfile,
        resume_text: str,
        attachment: Path,
    ) -> EmailDraft:
        if not job.posting.emails:
            raise ValueError(f"Job {job.id} has no apply email address")
        rendered = self.cover_note(job, profile, resume_text)
        return EmailDraft(
            to=job.posting.emails[0],
            subject=f"Application for {job.posting.title} - {profile.name}",
            body=rendered,
            attachment=attachment,
        )

    def cover_note(self, job: JobRecord, profile: CandidateProfile, resume_text: str) -> str:
        """Greeting + LLM body + signature, with the no-salary-figure check applied."""
        user_prompt = (
            f"CANDIDATE NAME: {profile.name}\n"
            f"SALARY POLICY: {profile.salary_policy}\n"
            f"CANDIDATE CV:\n{resume_text[:4_000]}\n\n"
            f"ROLE: {job.posting.title}\n"
            f"COMPANY: {job.posting.company}\n"
            f"LOCATION: {job.posting.location or 'not stated'}\n"
            f"JOB DESCRIPTION:\n{job.posting.description[:4_000]}"
        )
        body = self._llm.text(system=SYSTEM_PROMPT, user=user_prompt).strip()
        if contains_salary_figure(body):
            body = self._llm.text(
                system=SYSTEM_PROMPT
                + "\nCRITICAL: Your previous draft included a salary number. "
                + "Remove all numbers and currencies.",
                user=user_prompt,
            ).strip()
            if contains_salary_figure(body):
                raise ValueError("Generated draft still contains a salary figure")

        signature = profile.signature.strip() or f"Best regards,\n{profile.name}"
        return self._template.render(body=body, signature=signature).strip() + "\n"
