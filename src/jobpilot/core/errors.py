"""Application-specific exception hierarchy.

Every error jobpilot raises on purpose inherits from JobpilotError, so the
command line can catch one type and show a clear message instead of a traceback.
"""

from __future__ import annotations


class JobpilotError(Exception):
    """Base error for all jobpilot failures."""


class ConfigError(JobpilotError):
    """Raised when configuration or profile files are missing or invalid."""


class DatabaseError(JobpilotError):
    """Raised when a database operation fails."""


class ProfileError(JobpilotError):
    """Raised when a candidate profile cannot be loaded or validated."""


class PortalError(JobpilotError):
    """A portal (ATS) form could not be filled or submitted."""
