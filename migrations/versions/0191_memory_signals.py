"""memory_signals: what session analysis found users teaching, correcting or missing, and per-conversation capture state

Revision ID: 0191_memory_signals
Revises: 0190_facets_knowledge_signals
Create Date: 2026-10-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0191_memory_signals"
down_revision: str | None = "0190_facets_knowledge_signals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_signals",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column("signal_ordinal", sa.Integer(), nullable=False),
        sa.Column("prompt_version", sa.Integer(), nullable=False),
        sa.Column("conversation_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("user_id", sa.String(), nullable=True),
        sa.Column("signal_kind", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=False),
        sa.Column("statement", sa.Text(), server_default="", nullable=False),
        sa.Column("evidence_quote", sa.Text(), server_default="", nullable=False),
        sa.Column("evidence_turn_ids", sa.JSON(), nullable=True),
        sa.Column("audience_hint", sa.String(), nullable=True),
        sa.Column("entities", sa.JSON(), nullable=True),
        sa.Column("pii_findings", sa.JSON(), nullable=True),
        sa.Column("model", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "source", "thread_id", "signal_ordinal", "prompt_version", name="uq_memory_signals_conversation"
        ),
    )
    op.create_index("idx_memory_signals_kind_created", "memory_signals", ["signal_kind", "created_at"], unique=False)
    op.create_index("idx_memory_signals_conversation", "memory_signals", ["source", "thread_id"], unique=False)
    op.create_table(
        "memory_signal_captures",
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("thread_id", sa.String(), nullable=False),
        sa.Column("prompt_version", sa.Integer(), nullable=False),
        sa.Column("conversation_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("knowledge_signals", sa.JSON(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("source", "thread_id", "prompt_version", name="pk_memory_signal_captures"),
    )
    op.create_index(
        "idx_memory_signal_captures_status",
        "memory_signal_captures",
        ["source", "prompt_version", "status"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_memory_signal_captures_status", table_name="memory_signal_captures")
    op.drop_table("memory_signal_captures")
    op.drop_index("idx_memory_signals_conversation", table_name="memory_signals")
    op.drop_index("idx_memory_signals_kind_created", table_name="memory_signals")
    op.drop_table("memory_signals")
