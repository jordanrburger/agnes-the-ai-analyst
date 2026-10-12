"""report actions: per-version declarations and durable action runs

Revision ID: 0275_report_actions
Revises: 0274_agent_memory_client_session
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0275_report_actions"
down_revision: str | Sequence[str] | None = "0274_agent_memory_client_session"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "report_action_runs"


def upgrade() -> None:
    bind = op.get_bind()
    version_columns = {c["name"] for c in sa.inspect(bind).get_columns("artifact_versions")}
    if "actions" not in version_columns:
        op.add_column("artifact_versions", sa.Column("actions", JSONB(), nullable=True))
    if "actions_hash" not in version_columns:
        op.add_column("artifact_versions", sa.Column("actions_hash", sa.String(), nullable=True))
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        return
    op.create_table(
        _TABLE,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("version_number", sa.Integer(), nullable=False),
        sa.Column("action_id", sa.String(), nullable=False),
        sa.Column("actions_hash", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("template_fingerprint", sa.String(), nullable=False),
        sa.Column("reader_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("scope_mode", sa.String(), nullable=False),
        sa.Column("scope_key", sa.String(), nullable=False),
        sa.Column("frozen_payload", JSONB(), nullable=False),
        sa.Column("payload_hash", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'prepared'")),
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("external_link", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(), nullable=True),
        sa.Column("prepared_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "status IN ('prepared', 'running', 'succeeded', 'failed', 'unknown', 'cancelled', 'expired')",
            name="ck_report_action_runs_status",
        ),
        sa.CheckConstraint("scope_mode IN ('viewer', 'shared')", name="ck_report_action_runs_scope_mode"),
    )
    op.create_index("ix_report_action_runs_session", _TABLE, ["session_id"])
    op.create_index("ix_report_action_runs_reader", _TABLE, ["reader_user_id", "created_at"])
    op.create_index(
        "uq_report_action_runs_prepared",
        _TABLE,
        ["artifact_id", "version_number", "action_id", "reader_user_id"],
        unique=True,
        postgresql_where=sa.text("status = 'prepared'"),
    )
    op.create_index(
        "uq_report_action_runs_reserved",
        _TABLE,
        ["artifact_id", "version_number", "action_id", "scope_key"],
        unique=True,
        postgresql_where=sa.text("status IN ('running', 'succeeded', 'unknown')"),
    )


def downgrade() -> None:
    bind = op.get_bind()
    if _TABLE in set(sa.inspect(bind).get_table_names()):
        op.drop_table(_TABLE)
    version_columns = {c["name"] for c in sa.inspect(bind).get_columns("artifact_versions")}
    if "actions_hash" in version_columns:
        op.drop_column("artifact_versions", "actions_hash")
    if "actions" in version_columns:
        op.drop_column("artifact_versions", "actions")
