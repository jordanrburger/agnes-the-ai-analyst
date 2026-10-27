"""Memory items record who retired them, why, and through which proposal

Revision ID: 0407_memory_item_retired_by
Revises: 0406_workflow_budget_checked_at
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0407_memory_item_retired_by"
down_revision: str | Sequence[str] | None = "0406_workflow_budget_checked_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("memory_items", sa.Column("retired_by", sa.String(), nullable=True))
    op.add_column("memory_items", sa.Column("retired_note", sa.String(), nullable=True))
    op.add_column("memory_items", sa.Column("retired_by_proposal_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("memory_items", "retired_by_proposal_id")
    op.drop_column("memory_items", "retired_note")
    op.drop_column("memory_items", "retired_by")
