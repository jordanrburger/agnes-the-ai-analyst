from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0497_issue_external_resolved_by"
down_revision: str | Sequence[str] | None = "0496_retire_decision_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("issue_reports", sa.Column("external_resolved_by", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("issue_reports", "external_resolved_by")
