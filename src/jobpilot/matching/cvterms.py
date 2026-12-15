"""What the CV says about the candidate: job titles, skills, experience and level.

The AI reads each CV once. The result is saved in data/cache (keyed by the PDF's SHA-256),
so a CV is only read again when its file changes. These terms drive the job search
(extra keywords) and the free relevance filter that runs before any AI scoring.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Callable
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from jobpilot.core.errors import ProfileError
from jobpilot.core.models import CandidateProfile, JobLevel
from jobpilot.infra.llm import LLMClient
from jobpilot.matching.resumes import extract_pdf_text

log = logging.getLogger(__name__)

SYSTEM_PROMPT = """You help a job seeker decide what to search for, from their CV only.
titles: job titles this person should search for, most relevant first. Use short, common
job-board titles (for example "web developer", "QA engineer"). Never invent roles the CV
does not support.
skills: the concrete skills, tools and technologies the CV shows (for example "python",
"react", "seo"). Single names or short phrases, no sentences.
years_experience: total years of professional experience the CV shows, or null if unclear.
level: intern, junior, mid or senior, judged from the CV, or null if unclear."""

MAX_CV_CHARS = 8_000  # enough for any normal CV; keeps the cost of one call small


class CvTerms(BaseModel):
    """What the AI found in one CV. The user can still edit the keywords it leads to."""

    titles: list[str] = Field(default_factory=list, max_length=12)
    skills: list[str] = Field(default_factory=list, max_length=40)
    years_experience: int | None = Field(default=None, ge=0, le=60)
    level: JobLevel | None = None


def _dedupe(items: list[str]) -> list[str]:
    """Trim, drop blanks and repeats (ignoring case), keep the original order."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for item in items:
        word = item.strip()
        if word and word.casefold() not in seen:
            seen.add(word.casefold())
            cleaned.append(word)
    return cleaned


def clean_terms(raw: CvTerms) -> CvTerms:
    """Tidy the lists the AI returned."""
    return raw.model_copy(update={"titles": _dedupe(raw.titles), "skills": _dedupe(raw.skills)})


def extract_terms(llm: LLMClient, cv_text: str) -> CvTerms:
    """Ask the AI to read one CV's text and return its titles, skills, years and level."""
    reply = llm.structured(
        system=SYSTEM_PROMPT, user=f"CV:\n{cv_text[:MAX_CV_CHARS]}", schema=CvTerms
    )
    return clean_terms(reply)


def merge_terms(terms: dict[str, CvTerms]) -> CvTerms:
    """Combine every CV variant into one set (titles and skills in order, deduplicated)."""
    titles = _dedupe([t for item in terms.values() for t in item.titles])
    skills = _dedupe([s for item in terms.values() for s in item.skills])
    years = [item.years_experience for item in terms.values() if item.years_experience is not None]
    levels = [item.level for item in terms.values() if item.level is not None]
    return CvTerms(
        titles=titles[:12],
        skills=skills[:40],
        years_experience=max(years) if years else None,
        level=levels[0] if levels else None,
    )


def load_cv_terms(
    profile_name: str,
    profiles_dir: Path,
    profile: CandidateProfile,
    llm_factory: Callable[[], LLMClient],
    *,
    cache_dir: Path = Path("data/cache"),
) -> dict[str, CvTerms]:
    """Terms for every CV variant, asking the AI only for CVs that are new or changed.

    `llm_factory` is called lazily, so a fully cached profile never needs an AI key.
    Raises ProfileError when the profile has no CV.
    """
    if not profile.resumes:
        raise ProfileError(f"No resumes configured in profile '{profile_name}'.")

    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / f"cv_terms_{profile_name}.json"
    cached: dict[str, dict[str, object]] = {}
    if cache_file.is_file():
        try:
            loaded = json.loads(cache_file.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cached = loaded
        except (json.JSONDecodeError, OSError):
            cached = {}  # a broken cache is ignored and rebuilt

    result: dict[str, CvTerms] = {}
    updated: dict[str, dict[str, object]] = {}
    for variant, rel_path in profile.resumes.items():
        pdf_path = profiles_dir / profile_name / rel_path
        if not pdf_path.is_file():
            raise ProfileError(f"Missing CV PDF for variant '{variant}': {pdf_path}")
        digest = hashlib.sha256(pdf_path.read_bytes()).hexdigest()
        entry = cached.get(variant)
        if isinstance(entry, dict) and entry.get("sha256") == digest:
            try:
                result[variant] = CvTerms.model_validate(entry.get("terms"))
                updated[variant] = entry
                continue
            except ValidationError:
                pass  # a damaged entry is read again below
        text = extract_pdf_text(pdf_path)
        if not text.strip():
            raise ProfileError(f"Could not extract any text from CV PDF: {pdf_path}")
        terms = extract_terms(llm_factory(), text)
        result[variant] = terms
        updated[variant] = {"sha256": digest, "terms": terms.model_dump(mode="json")}

    if updated != cached:
        cache_file.write_text(json.dumps(updated), encoding="utf-8")
    return result
