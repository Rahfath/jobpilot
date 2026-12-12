"""Greenhouse application forms (boards.greenhouse.io, job-boards.greenhouse.io).

Only the CSS selectors are listed here. The shared logic in SelectorAdapter does the rest.
"""

from __future__ import annotations

from jobpilot.delivery.portal.base import SelectorAdapter


class GreenhouseAdapter(SelectorAdapter):
    """Fills Greenhouse forms. Each field lists selectors to try, in order."""

    name = "greenhouse"
    text_fields = {
        "first_name": ("#first_name", "input[name='job_application[first_name]']"),
        "last_name": ("#last_name", "input[name='job_application[last_name]']"),
        "email": ("#email", "input[name='job_application[email]']"),
        "phone": ("#phone", "input[name='job_application[phone]']"),
    }
    file_selectors = ("input[type='file']#resume", "input[type='file']")
    cover_selectors = (
        "textarea#cover_letter_text",
        "textarea[name='job_application[cover_letter_text]']",
    )
    submit_selectors = ("#submit_app", "button[type='submit']", "input[type='submit']")
