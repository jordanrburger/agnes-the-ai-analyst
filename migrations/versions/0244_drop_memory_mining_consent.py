"""Drop memory_mining_consent and retire queued jobs of removed kinds

Revision ID: 0244_drop_memory_mining_consent
Revises: 0243_memory_signal_consumption
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0244_drop_memory_mining_consent"
down_revision: str | Sequence[str] | None = "0243_memory_signal_consumption"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("memory_mining_consent", if_exists=True)
    op.execute(
        sa.text(
            "UPDATE jobs SET status = 'failed', finished_at = CURRENT_TIMESTAMP, lease_expires_at = NULL, "
            "error = 'job kind removed' "
            "WHERE kind IN ('corporate-memory', 'next-action-mining') AND status IN ('queued', 'running')"
        )
    )


def downgrade() -> None:
    op.create_table(
        "memory_mining_consent",
        sa.Column("user_email", sa.String(), nullable=False),
        sa.Column("opted_in_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("opted_out_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("user_email"),
    )
