"""Database engine, SQLite WAL configuration, and session factory."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from jobpilot.infra.tables import Base

_EXTRA_JOB_COLUMNS: tuple[tuple[str, str], ...] = (
    ("cv_variant", "VARCHAR(64)"),
    ("embed_score", "FLOAT"),
    ("match_score", "INTEGER"),
    ("matched_skills_json", "TEXT"),
    ("missing_skills_json", "TEXT"),
    ("match_reason", "TEXT"),
    ("draft_to", "VARCHAR(255)"),
    ("draft_subject", "VARCHAR(512)"),
    ("draft_body", "TEXT"),
    ("draft_attachment", "VARCHAR(512)"),
    ("my_status", "VARCHAR(128)"),
    ("notes", "TEXT"),
)


def _ensure_sqlite_columns(engine: Engine) -> None:
    """Add any columns introduced in later parts to an existing SQLite jobs table."""
    with engine.begin() as conn:
        existing = {row[1] for row in conn.execute(text("PRAGMA table_info(jobs)")).all()}
        for name, ddl_type in _EXTRA_JOB_COLUMNS:
            if name not in existing:
                conn.execute(text(f"ALTER TABLE jobs ADD COLUMN {name} {ddl_type}"))


def _configure_sqlite(dbapi_connection: Any, _connection_record: Any) -> None:
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA busy_timeout=5000;")
    cursor.close()


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine and enable SQLite WAL mode when using SQLite."""
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)

    engine = create_engine(database_url, future=True)
    if url.drivername.startswith("sqlite"):
        event.listen(engine, "connect", _configure_sqlite)
    Base.metadata.create_all(engine)
    if url.drivername.startswith("sqlite"):
        _ensure_sqlite_columns(engine)
    return engine


def create_session_factory(database_url: str) -> sessionmaker[Session]:
    """Create a configured sessionmaker bound to the initialized engine."""
    engine = create_db_engine(database_url)
    return sessionmaker(bind=engine, expire_on_commit=False)
