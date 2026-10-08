"""User preferences: preferred language

Revision ID: 0230_user_preferences
Revises: 0229_agent_run_end_facts
Create Date: 2026-10-08
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0230_user_preferences"
down_revision: str | Sequence[str] | None = "0229_agent_run_end_facts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_preferences",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("language", sa.String(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("user_id"),
        sa.CheckConstraint("language IN ('cs', 'en')", name="ck_user_preferences_language"),
    )


def downgrade() -> None:
    op.drop_table("user_preferences")
