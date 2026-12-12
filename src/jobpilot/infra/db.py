"""Database engine, SQLite WAL configuration, and session factory.

SQLite is a single file on disk (data/jobpilot.db). WAL mode lets the tool
read and write at the same time, and the busy timeout makes it wait instead
of failing when the file is briefly locked.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session, sessionmaker

from jobpilot.infra.tables import Base

# Columns added after the first release. Older databases get them added automatically.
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
        # PRAGMA table_info lists the columns that already exist; row[1] is the name.
        existing = {row[1] for row in conn.execute(text("PRAGMA table_info(jobs)")).all()}
        for name, ddl_type in _EXTRA_JOB_COLUMNS:
            if name not in existing:
                conn.execute(text(f"ALTER TABLE jobs ADD COLUMN {name} {ddl_type}"))


def _configure_sqlite(dbapi_connection: Any, _connection_record: Any) -> None:
    """Run on every new SQLite connection to set its safety and speed options."""
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")  # readers do not block the writer
    cursor.execute("PRAGMA foreign_keys=ON;")  # enforce foreign-key rules
    cursor.execute("PRAGMA busy_timeout=5000;")  # wait up to 5 s for a lock
    cursor.close()


def create_db_engine(database_url: str) -> Engine:
    """Create a SQLAlchemy engine and enable SQLite WAL mode when using SQLite.

    Also creates the tables and any missing columns, so this is safe to call on every start.
    """
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        Path(url.database).parent.mkdir(parents=True, exist_ok=True)  # make the data/ folder

    engine = create_engine(database_url, future=True)
    if url.drivername.startswith("sqlite"):
        event.listen(engine, "connect", _configure_sqlite)
    Base.metadata.create_all(engine)  # create tables that do not exist yet
    if url.drivername.startswith("sqlite"):
        _ensure_sqlite_columns(engine)
    return engine


def create_session_factory(database_url: str) -> sessionmaker[Session]:
    """Create a configured sessionmaker bound to the initialized engine.

    expire_on_commit=False keeps loaded objects usable after a commit.
    """
    engine = create_db_engine(database_url)
    return sessionmaker(bind=engine, expire_on_commit=False)
