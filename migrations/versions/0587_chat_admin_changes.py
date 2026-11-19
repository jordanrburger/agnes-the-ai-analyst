"""chat admin changes, outside content marks and outside values

Revision ID: 0587_chat_admin_changes
Revises: 0586_session_analysis_snapshots
Create Date: 2026-11-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0587_chat_admin_changes"
down_revision: str | Sequence[str] | None = "0586_session_analysis_snapshots"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_admin_changes",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("chat_session_id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("category", sa.String(), nullable=False),
        sa.Column("policy", sa.String(), nullable=False),
        sa.Column("ask_reason", postgresql.JSONB(), nullable=True),
        sa.Column("initiator", sa.String(), nullable=False),
        sa.Column("tool_name", sa.String(), nullable=True),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column("path", sa.String(), nullable=False),
        sa.Column("route_template", sa.String(), nullable=True),
        sa.Column("content_type", sa.String(), nullable=True),
        sa.Column("request_digest", sa.String(), nullable=False),
        sa.Column("request_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("preview", postgresql.JSONB(), nullable=True),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("state_reason", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by_user_id", sa.String(), nullable=True),
        sa.Column("execution_jti", sa.String(), nullable=True),
        sa.Column("execution_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("result_status", sa.Integer(), nullable=True),
        sa.Column("result_content_type", sa.String(), nullable=True),
        sa.Column("result_encrypted", sa.LargeBinary(), nullable=True),
        sa.Column("result_truncated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("result_read_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("policy IN ('allow', 'ask')", name="ck_chat_admin_changes_policy"),
        sa.CheckConstraint(
            "state IN ('pending', 'approved', 'executed', 'failed', 'declined', 'expired')",
            name="ck_chat_admin_changes_state",
        ),
        sa.UniqueConstraint("execution_jti", name="uq_chat_admin_changes_execution_jti"),
    )
    op.create_index(
        "uq_chat_admin_changes_pending_digest",
        "chat_admin_changes",
        ["chat_session_id", "request_digest"],
        unique=True,
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_index("ix_chat_admin_changes_user_created", "chat_admin_changes", ["user_id", "created_at"])
    op.create_index("ix_chat_admin_changes_state_expires", "chat_admin_changes", ["state", "expires_at"])

    op.create_table(
        "chat_outside_content",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("source_kind", sa.String(), nullable=False),
        sa.Column("source_label", sa.String(), nullable=False),
        sa.Column(
            "first_seen_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("cleared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cleared_by_user_id", sa.String(), nullable=True),
    )
    op.create_index(
        "uq_chat_outside_content_uncleared",
        "chat_outside_content",
        ["session_id", "source_kind", "source_label"],
        unique=True,
        postgresql_where=sa.text("cleared_at IS NULL"),
    )

    op.create_table(
        "chat_outside_values",
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("value_hash", sa.LargeBinary(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("source_kind", sa.String(), nullable=False),
        sa.Column("source_label", sa.String(), nullable=False),
        sa.Column(
            "first_seen_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("session_id", "value_hash", name="pk_chat_outside_values"),
        sa.CheckConstraint("octet_length(value_hash) = 8", name="ck_chat_outside_values_hash_len"),
    )


def downgrade() -> None:
    op.drop_table("chat_outside_values")
    op.drop_index("uq_chat_outside_content_uncleared", table_name="chat_outside_content")
    op.drop_table("chat_outside_content")
    op.drop_index("ix_chat_admin_changes_state_expires", table_name="chat_admin_changes")
    op.drop_index("ix_chat_admin_changes_user_created", table_name="chat_admin_changes")
    op.drop_index("uq_chat_admin_changes_pending_digest", table_name="chat_admin_changes")
    op.drop_table("chat_admin_changes")
