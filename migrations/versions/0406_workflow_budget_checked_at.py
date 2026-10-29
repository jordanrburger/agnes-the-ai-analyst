"""workflow budget reservations: remember when an unknown agent cost was last looked at

Revision ID: 0406_workflow_budget_checked_at
Revises: 0405_workflow_watcher
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0406_workflow_budget_checked_at"
down_revision: str | Sequence[str] | None = "0405_workflow_watcher"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workflow_budget_reservations", sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("workflow_budget_reservations", "checked_at")
