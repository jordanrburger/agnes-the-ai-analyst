"""memory_signals: explicit-capture origin, per-signal consumption and claims; evidence confirmation

Revision ID: 0258_memory_explicit_capture
Revises: 0257_artifact_verified_numbers
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0258_memory_explicit_capture"
down_revision: str | None = "0257_artifact_verified_numbers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "memory_signals", sa.Column("origin", sa.String(), nullable=False, server_default="session_analysis")
    )
    op.add_column("memory_signals", sa.Column("turn_id", sa.String(), nullable=True))
    op.add_column("memory_signals", sa.Column("capture_id", sa.String(), nullable=True))
    op.add_column("memory_signals", sa.Column("confirmed_by_user", sa.Boolean(), nullable=True))
    op.add_column("memory_signals", sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memory_signals", sa.Column("consumed_by_proposal_id", sa.String(), nullable=True))
    op.add_column("memory_signals", sa.Column("claimed_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("memory_signals", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"))
    op.drop_constraint("uq_memory_signals_conversation", "memory_signals", type_="unique")
    op.create_index(
        "uq_memory_signals_conversation",
        "memory_signals",
        ["source", "thread_id", "signal_ordinal", "prompt_version"],
        unique=True,
        postgresql_where=sa.text("origin = 'session_analysis'"),
    )
    op.create_index(
        "uq_memory_signals_capture",
        "memory_signals",
        ["source", "thread_id", "turn_id", "capture_id"],
        unique=True,
        postgresql_where=sa.text("origin = 'explicit_capture'"),
    )
    op.create_index(
        "idx_memory_signals_direct_unconsumed",
        "memory_signals",
        ["created_at"],
        postgresql_where=sa.text("origin <> 'session_analysis' AND consumed_at IS NULL"),
    )
    op.add_column("improvement_proposal_evidence", sa.Column("confirmed_by_user", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.execute("UPDATE agent_memories SET status = 'archived' WHERE status = 'suggested'")
    op.drop_column("improvement_proposal_evidence", "confirmed_by_user")
    op.drop_index("idx_memory_signals_direct_unconsumed", table_name="memory_signals")
    op.drop_index("uq_memory_signals_capture", table_name="memory_signals")
    op.drop_index("uq_memory_signals_conversation", table_name="memory_signals")
    op.execute("DELETE FROM memory_signals WHERE origin <> 'session_analysis'")
    op.create_unique_constraint(
        "uq_memory_signals_conversation",
        "memory_signals",
        ["source", "thread_id", "signal_ordinal", "prompt_version"],
    )
    for column in (
        "attempts",
        "claimed_until",
        "consumed_by_proposal_id",
        "consumed_at",
        "confirmed_by_user",
        "capture_id",
        "turn_id",
        "origin",
    ):
        op.drop_column("memory_signals", column)
