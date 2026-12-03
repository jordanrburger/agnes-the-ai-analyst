"""instance mirror: the copy marker on root Brain tables, sync cursors, the person map, run reports and released samples

Revision ID: 261203_instance_mirror
Revises: 0731_ontology_draft_auto
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "261203_instance_mirror"
down_revision: str | Sequence[str] | None = "0731_ontology_draft_auto"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

MARKED_TABLES = (
    "client_sessions",
    "chat_sessions",
    "session_facets",
    "memory_signals",
    "memory_items",
    "improvement_proposals",
    "memory_open_questions",
    "company_decisions",
    "memory_checks",
    "memory_open_question_groups",
)


def upgrade() -> None:
    for table in MARKED_TABLES:
        op.add_column(table, sa.Column("mirrored_from", sa.String(), nullable=True))
    op.create_table(
        "instance_mirror_cursors",
        sa.Column("entity", sa.String(), primary_key=True),
        sa.Column("cursor_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cursor_key", JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
    )
    op.create_table(
        "instance_mirror_people",
        sa.Column("source_user_id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("email", sa.String(), nullable=False),
        sa.Column("created", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("mapped_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
    )
    op.create_index("ix_instance_mirror_people_user", "instance_mirror_people", ["user_id"])
    op.create_table(
        "instance_mirror_runs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("trigger", sa.String(), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column(
            "started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("report", JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("error", sa.Text(), nullable=True),
    )
    op.create_index("ix_instance_mirror_runs_kind_started", "instance_mirror_runs", ["kind", "started_at"])
    op.create_table(
        "instance_mirror_samples",
        sa.Column("source", sa.String(), primary_key=True),
        sa.Column("thread_id", sa.String(), primary_key=True),
        sa.Column(
            "released_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("released_by", sa.String(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("instance_mirror_samples")
    op.drop_index("ix_instance_mirror_runs_kind_started", table_name="instance_mirror_runs")
    op.drop_table("instance_mirror_runs")
    op.drop_index("ix_instance_mirror_people_user", table_name="instance_mirror_people")
    op.drop_table("instance_mirror_people")
    op.drop_table("instance_mirror_cursors")
    for table in reversed(MARKED_TABLES):
        op.drop_column(table, "mirrored_from")
