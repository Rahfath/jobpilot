"""The Alembic baseline matches the ORM schema and coexists with app-created databases."""

from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect

from jobpilot.infra.db import create_session_factory
from jobpilot.infra.tables import JobRow

ROOT = Path(__file__).resolve().parents[2]


def _config() -> Config:
    cfg = Config(str(ROOT / "alembic.ini"))
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    return cfg


def test_upgrade_creates_the_orm_schema(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    db = tmp_path / "m.db"
    monkeypatch.setenv("JOBPILOT_DATABASE_URL", f"sqlite:///{db}")
    monkeypatch.chdir(tmp_path)
    command.upgrade(_config(), "head")

    columns = {c["name"] for c in inspect(create_engine(f"sqlite:///{db}")).get_columns("jobs")}
    assert columns == {c.name for c in JobRow.__table__.columns}


def test_upgrade_is_a_noop_on_app_created_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = tmp_path / "app.db"
    create_session_factory(f"sqlite:///{db}")  # the app creates the table itself
    monkeypatch.setenv("JOBPILOT_DATABASE_URL", f"sqlite:///{db}")
    monkeypatch.chdir(tmp_path)
    command.upgrade(_config(), "head")  # must not raise "table already exists"
