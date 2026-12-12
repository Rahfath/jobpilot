"""Logging setup: Rich console output plus a rotating file in data/logs/."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler


def setup_logging(
    logs_dir: Path = Path("data/logs"),
    level: int = logging.INFO,
    console: Console | None = None,
) -> logging.Logger:
    """Configure root jobpilot logger with Rich console and 5 x 1 MB rotating file.

    Call this once at start-up. Calling it again replaces the old handlers,
    so messages are never printed twice.
    """
    logs_dir.mkdir(parents=True, exist_ok=True)  # create data/logs if missing
    logger = logging.getLogger("jobpilot")
    logger.setLevel(level)
    logger.handlers.clear()
    logger.propagate = False  # do not also send messages to the root logger

    # Coloured, readable messages on screen.
    console_handler = RichHandler(
        console=console,
        rich_tracebacks=True,
        show_path=False,
    )
    console_handler.setLevel(level)
    console_handler.setFormatter(logging.Formatter("%(message)s", datefmt="[%X]"))

    file_handler = RotatingFileHandler(
        logs_dir / "jobpilot.log",
        maxBytes=1_000_000,
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(
        logging.Formatter("%(asctime)s | %(levelname)-8s | %(name)s | %(message)s")
    )

    logger.addHandler(console_handler)
    logger.addHandler(file_handler)
    return logger
