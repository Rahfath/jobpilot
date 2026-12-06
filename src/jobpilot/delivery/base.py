"""Protocol for application delivery backends."""

from __future__ import annotations

from typing import Protocol


class Applier(Protocol):
    """Sends or previews approved applications."""

    def send_approved(self, *, live: bool, max_count: int | None = None) -> object:
        """Process approved applications up to max_count."""
        ...
