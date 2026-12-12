"""Entry point for `python -m jobpilot`."""

from __future__ import annotations

from jobpilot.cli.app import app

if __name__ == "__main__":  # only run when executed directly, not when imported
    app()
