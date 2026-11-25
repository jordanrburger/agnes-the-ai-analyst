from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0532_drop_required_identity"
down_revision: str | Sequence[str] | None = "0531_workflow_run_error_code"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_column("table_registry", "access_policy_required_identity")


def downgrade() -> None:
    op.add_column("table_registry", sa.Column("access_policy_required_identity", sa.String(), nullable=True))
