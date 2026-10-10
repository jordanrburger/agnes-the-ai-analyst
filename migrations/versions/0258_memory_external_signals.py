"""memory_signals: external knowledge-base origin with withdrawal; evidence approval and withdrawal

Revision ID: 0258_memory_external_signals
Revises: 0257_memory_explicit_capture
Create Date: 2026-10-10
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0258_memory_external_signals"
down_revision: str | None = "0257_memory_explicit_capture"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("memory_signals", sa.Column("source_ref", sa.String(), nullable=True))
    op.add_column("memory_signals", sa.Column("external_id", sa.String(), nullable=True))
    op.add_column("memory_signals", sa.Column("approved_upstream", sa.Boolean(), nullable=True))
    op.add_column("memory_signals", sa.Column("content_hash", sa.String(), nullable=True))
    op.add_column("memory_signals", sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "uq_memory_signals_external",
        "memory_signals",
        ["source", "source_ref", "external_id"],
        unique=True,
        postgresql_where=sa.text("origin = 'external_kb'"),
    )
    op.add_column("improvement_proposal_evidence", sa.Column("approved_upstream", sa.Boolean(), nullable=True))
    op.add_column(
        "improvement_proposal_evidence", sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("improvement_proposal_evidence", "withdrawn_at")
    op.drop_column("improvement_proposal_evidence", "approved_upstream")
    op.drop_index("uq_memory_signals_external", table_name="memory_signals")
    op.execute("DELETE FROM memory_signals WHERE origin = 'external_kb'")
    for column in ("withdrawn_at", "content_hash", "approved_upstream", "external_id", "source_ref"):
        op.drop_column("memory_signals", column)
