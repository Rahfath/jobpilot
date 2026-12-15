"""What the "Suggest from my CV" button shows: search keywords and years of experience."""

from __future__ import annotations

from pydantic import BaseModel, Field

from jobpilot.matching.cvterms import CvTerms


class CvSuggestions(BaseModel):
    """What the AI proposes from a CV. The user chooses what to keep."""

    keywords: list[str] = Field(default_factory=list, max_length=12)
    years_experience: int | None = Field(default=None, ge=0, le=60)


def suggestions_from_terms(terms: CvTerms) -> CvSuggestions:
    """The button shows the CV's job titles as keywords, plus the years of experience."""
    return CvSuggestions(keywords=list(terms.titles), years_experience=terms.years_experience)
