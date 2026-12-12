"""Lever application forms (jobs.lever.co/<company>/<id>/apply)."""

from __future__ import annotations

from urllib.parse import urlparse

from jobpilot.delivery.portal.base import SelectorAdapter


class LeverAdapter(SelectorAdapter):
    """Fills Lever forms. Each field lists selectors to try, in order."""

    name = "lever"
    text_fields = {
        "name": ("input[name='name']",),
        "email": ("input[name='email']",),
        "phone": ("input[name='phone']",),
        "linkedin": ("input[name='urls[LinkedIn]']",),
    }
    file_selectors = ("input[name='resume']", "input[type='file']")
    cover_selectors = ("textarea[name='comments']",)
    submit_selectors = ("#btn-submit", "button[type='submit']")

    def apply_url(self, url: str) -> str:
        """Lever posting pages link to `/apply`; go straight to the form."""
        parsed = urlparse(url)
        if parsed.path.rstrip("/").endswith("/apply"):
            return url
        return parsed._replace(path=parsed.path.rstrip("/") + "/apply", query="").geturl()
