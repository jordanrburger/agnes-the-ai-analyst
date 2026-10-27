"""otlp_inbox: OTLP export requests stored first, processed by the worker

Revision ID: 0419_otlp_inbox
Revises: 0418_usage_turn_days_long_prompt
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0419_otlp_inbox"
down_revision: str | Sequence[str] | None = "0418_usage_turn_days_long_prompt"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "otlp_inbox",
        sa.Column("id", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("signal", sa.String(), nullable=False),
        sa.Column("token_id", sa.String(), nullable=True),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("folder", sa.String(), nullable=True),
        sa.Column("encoding", sa.String(), nullable=True),
        sa.Column("body", sa.LargeBinary(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("claim_token", sa.String(), nullable=True),
        sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("failed_reason", sa.String(), nullable=True),
        sa.Column("failed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("failed_version", sa.String(), nullable=True),
        sa.CheckConstraint("state in ('pending', 'failed')", name="ck_otlp_inbox_state"),
    )
    op.create_index(
        "ix_otlp_inbox_pending",
        "otlp_inbox",
        ["id"],
        postgresql_include=["size_bytes"],
        postgresql_where=sa.text("state = 'pending'"),
    )
    op.create_index(
        "ix_otlp_inbox_failed",
        "otlp_inbox",
        ["received_at"],
        postgresql_where=sa.text("state = 'failed'"),
    )
    op.create_index("ix_otlp_inbox_user", "otlp_inbox", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_otlp_inbox_user", table_name="otlp_inbox")
    op.drop_index("ix_otlp_inbox_failed", table_name="otlp_inbox")
    op.drop_index("ix_otlp_inbox_pending", table_name="otlp_inbox")
    op.drop_table("otlp_inbox")
