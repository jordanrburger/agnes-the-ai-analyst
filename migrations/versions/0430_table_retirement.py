from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0430_table_retirement"
down_revision: str | Sequence[str] | None = "0429_workflow_activation_note"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("table_registry", sa.Column("retired_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("table_registry", sa.Column("replaced_by", sa.String(), nullable=True))
    op.add_column("table_registry", sa.Column("retired_note", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("table_registry", "retired_note")
    op.drop_column("table_registry", "replaced_by")
    op.drop_column("table_registry", "retired_at")
