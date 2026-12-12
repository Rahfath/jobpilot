"""Fallback adapter: the LLM maps profile facts onto whatever form fields the page has."""

from __future__ import annotations

import json
import logging

from pydantic import BaseModel, Field

from jobpilot.core.errors import PortalError
from jobpilot.delivery.portal.base import FormPage, PortalApplication
from jobpilot.infra.llm import LLMClient

log = logging.getLogger(__name__)

# Runs in the browser. Lists visible, editable fields with a selector that is unique enough to fill them.
_COLLECT_FIELDS_JS = """
() => {
  const out = [];
  document.querySelectorAll('input, textarea, select').forEach((el) => {
    const type = (el.getAttribute('type') || el.tagName).toLowerCase();
    if (['hidden', 'submit', 'button', 'checkbox', 'radio', 'file'].includes(type)) return;
    if (!el.offsetParent) return;
    const sel = el.id ? '#' + CSS.escape(el.id)
      : el.name ? el.tagName.toLowerCase() + '[name="' + el.name + '"]' : null;
    if (!sel) return;
    const label = (el.labels && el.labels[0] ? el.labels[0].innerText : '')
      || el.getAttribute('aria-label') || el.placeholder || '';
    out.push({selector: sel, label: label.trim().slice(0, 120), type});
  });
  return out;
}
"""

SYSTEM_PROMPT = """You fill a job application form for one candidate.
You get the candidate's facts and a list of form fields (selector, label, type).
Return only fields you can answer from those facts. NEVER invent facts, salary figures,
visa status or work history; leave anything else out and the candidate will fill it by hand."""


class _Fill(BaseModel):
    """One field the AI wants to fill: which element, and with what text."""

    selector: str
    value: str


class _FormPlan(BaseModel):
    """The AI's full answer: a list of fills."""

    fills: list[_Fill] = Field(default_factory=list)


class GenericAdapter:
    """Works on any form: the AI decides which field gets which fact."""

    name = "generic"

    def __init__(self, llm: LLMClient) -> None:
        self._llm = llm

    def can_handle(self, url: str) -> bool:
        return True  # last resort; registered after the specific adapters

    def apply_url(self, url: str) -> str:
        return url

    def fill(self, page: FormPage, application: PortalApplication) -> None:
        """Ask the AI which fields to fill, then fill only the ones it names on this page."""
        fields = page.evaluate(_COLLECT_FIELDS_JS)
        if not isinstance(fields, list) or not fields:
            log.warning("Generic adapter found no form fields")
            return
        allowed = {f["selector"] for f in fields if isinstance(f, dict) and "selector" in f}
        facts = {
            "name": application.name,
            "first_name": application.first_name,
            "last_name": application.last_name,
            "email": application.email,
            "phone": application.phone,
            "linkedin": application.linkedin,
            "cover_note": application.cover_note,
        }
        plan = self._llm.structured(
            system=SYSTEM_PROMPT,
            user=f"CANDIDATE FACTS:\n{json.dumps(facts)}\n\nFORM FIELDS:\n{json.dumps(fields)}",
            schema=_FormPlan,
        )
        for item in plan.fills:
            # Ignore any selector the AI made up that is not on the page.
            if item.selector in allowed and item.value.strip():
                page.fill(item.selector, item.value)
        if page.query_selector("input[type='file']") is not None:
            page.set_input_files("input[type='file']", str(application.resume))

    def submit(self, page: FormPage) -> None:
        """Click the first generic submit button found."""
        for selector in ("button[type='submit']", "input[type='submit']"):
            if page.query_selector(selector) is not None:
                page.click(selector)
                return
        raise PortalError("generic: submit button not found")
