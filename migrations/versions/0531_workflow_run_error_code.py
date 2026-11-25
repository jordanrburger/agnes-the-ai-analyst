from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0531_workflow_run_error_code"
down_revision: str | Sequence[str] | None = "0530_owned_groups"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workflow_runs", sa.Column("error_code", sa.String(), nullable=True))
    op.add_column("workflow_runs", sa.Column("error_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("workflow_runs", "error_at")
    op.drop_column("workflow_runs", "error_code")
