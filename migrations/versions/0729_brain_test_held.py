"""brain_test_held: notifications, pushes and jobs a Brain Score run held back

Revision ID: 0729_brain_test_held
Revises: 0728_brain_test_data
Create Date: 2026-12-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0729_brain_test_held"
down_revision: str | Sequence[str] | None = "0728_brain_test_data"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "brain_test_held",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("effect", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=True),
        sa.Column("recipient", sa.String(), nullable=True),
        sa.Column("title", sa.String(), nullable=True),
        sa.Column("target_type", sa.String(), nullable=True),
        sa.Column("target_id", sa.String(), nullable=True),
        sa.Column(
            "held_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
        ),
        sa.Column("test_run_id", sa.String(), nullable=True),
    )
    op.create_index(
        "ix_brain_test_held_test_run",
        "brain_test_held",
        ["test_run_id"],
        postgresql_where=sa.text("test_run_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_brain_test_held_test_run", table_name="brain_test_held")
    op.drop_table("brain_test_held")
