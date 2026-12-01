"""memory_signal_placements: where each conversation remark was placed

Revision ID: 0710_memory_signal_placements
Revises: 0709_artifact_prepared_numbers
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0710_memory_signal_placements"
down_revision: str | Sequence[str] | None = "0709_artifact_prepared_numbers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "memory_signal_placements",
        sa.Column("signal_id", sa.String(), nullable=False),
        sa.Column("place", sa.String(), nullable=False),
        sa.Column("subject_kind", sa.String(), nullable=True),
        sa.Column("subject", sa.String(), nullable=True),
        sa.Column("scope", sa.String(), nullable=True),
        sa.Column("states_rule", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("reason", sa.Text(), server_default="", nullable=False),
        sa.Column("proposal_id", sa.String(), nullable=True),
        sa.Column("topic_id", sa.String(), nullable=True),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("placed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("signal_id", name="pk_memory_signal_placements"),
        sa.ForeignKeyConstraint(
            ["signal_id"],
            ["memory_signals.id"],
            name="fk_memory_signal_placements_signal",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "place IN ('definition', 'brief', 'question', 'drop', 'data_request')",
            name="ck_memory_signal_placements_place",
        ),
        sa.CheckConstraint(
            "subject_kind IS NULL OR subject_kind IN ('existing_table', 'new_table', 'access')",
            name="ck_memory_signal_placements_subject_kind",
        ),
    )
    op.create_index("ix_memory_signal_placements_place_settled", "memory_signal_placements", ["place", "settled_at"])


def downgrade() -> None:
    op.drop_index("ix_memory_signal_placements_place_settled", table_name="memory_signal_placements")
    op.drop_table("memory_signal_placements")
