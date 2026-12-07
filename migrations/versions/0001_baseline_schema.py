"""baseline schema

Revision ID: 0001
Revises:

The app creates this table itself on first start, so the upgrade is skipped when it already
exists. Databases made by the app need only `alembic stamp head`. Future schema changes go in
new revisions: `alembic revision --autogenerate -m "describe change"`.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "jobs" in sa.inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        "jobs",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("dedupe_key", sa.String(255), nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.Column("title", sa.String(255), nullable=False),
        sa.Column("company", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("location", sa.String(255)),
        sa.Column("url", sa.String(1024)),
        sa.Column("emails_json", sa.Text(), nullable=False),
        sa.Column("date_posted", sa.Date()),
        sa.Column("work_type", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("status_reason", sa.Text()),
        sa.Column("cv_variant", sa.String(64)),
        sa.Column("embed_score", sa.Float()),
        sa.Column("match_score", sa.Integer()),
        sa.Column("matched_skills_json", sa.Text()),
        sa.Column("missing_skills_json", sa.Text()),
        sa.Column("match_reason", sa.Text()),
        sa.Column("draft_to", sa.String(255)),
        sa.Column("draft_subject", sa.String(512)),
        sa.Column("draft_body", sa.Text()),
        sa.Column("draft_attachment", sa.String(512)),
        sa.Column("my_status", sa.String(128)),
        sa.Column("notes", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("applied_at", sa.DateTime(timezone=True)),
    )
    op.create_index("ix_jobs_dedupe_key", "jobs", ["dedupe_key"], unique=True)
    op.create_index("ix_jobs_status", "jobs", ["status"])


def downgrade() -> None:
    op.drop_table("jobs")
