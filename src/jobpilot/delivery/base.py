"""Protocol for application delivery backends.

A delivery backend is anything that sends or prepares applications for approved
jobs. Email sending is one; the browser-based portal flow is another.
"""

from __future__ import annotations

from typing import Protocol


class Applier(Protocol):
    """Sends or previews approved applications."""

    def send_approved(self, *, live: bool, max_count: int | None = None) -> object:
        """Process approved applications up to max_count.

        live=False means preview only: nothing is sent.
        """
        ...
