"""report actions: one-use dispatch authorizations

Revision ID: 0337_report_action_dispatches
Revises: 0336_data_apps_files_cache_ttl
Create Date: 2026-10-17
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0337_report_action_dispatches"
down_revision: str | None = "0336_data_apps_files_cache_ttl"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "report_action_dispatches"


def upgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("run_id", sa.String(), sa.ForeignKey("report_action_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("approval_id", sa.String(), nullable=False),
        sa.Column("runner_generation", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("tool_id", sa.String(), nullable=False),
        sa.Column("args_hash", sa.String(), nullable=False),
        sa.Column("arguments", JSONB(), nullable=False),
        sa.Column("preview", JSONB(), nullable=False),
        sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("retired_reason", sa.String(), nullable=True),
        sa.Column("runner_decision", sa.String(), nullable=True),
        sa.Column("is_error", sa.Boolean(), nullable=True),
        sa.Column("result_summary", sa.String(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("authorized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempt_finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('pending', 'authorized', 'consumed', 'retired')",
            name="ck_report_action_dispatches_state",
        ),
        sa.UniqueConstraint("session_id", "approval_id", name="uq_report_action_dispatches_approval"),
    )
    op.create_index("ix_report_action_dispatches_run", _TABLE, ["run_id"])
    op.create_index(
        "uq_report_action_dispatches_one_write",
        _TABLE,
        ["run_id"],
        unique=True,
        postgresql_where=sa.text("state = 'consumed'"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        op.drop_table(_TABLE)
