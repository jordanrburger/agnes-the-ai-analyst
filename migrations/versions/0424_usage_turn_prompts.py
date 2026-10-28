"""usage_turns.prompts and usage_turn_days.prompts: count prompts on the day of the turn that answers them.

Revision ID: 0424_usage_turn_prompts
Revises: 0423_workflow_restored_from
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0424_usage_turn_prompts"
down_revision: str | Sequence[str] | None = "0423_workflow_restored_from"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("usage_turns", sa.Column("prompts", sa.Integer(), nullable=True))
    op.add_column("usage_turn_days", sa.Column("prompts", sa.BigInteger(), nullable=True))


def downgrade() -> None:
    op.drop_column("usage_turn_days", "prompts")
    op.drop_column("usage_turns", "prompts")
