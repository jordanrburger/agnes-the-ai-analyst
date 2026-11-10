from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0517_data_app_trash"
down_revision: str | Sequence[str] | None = "0516_data_app_scaling_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "data_apps"


def _columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}


def upgrade() -> None:
    existing = _columns()
    if "trashed_at" not in existing:
        op.add_column(_TABLE, sa.Column("trashed_at", sa.DateTime(timezone=True), nullable=True))
    if "trashed_by" not in existing:
        op.add_column(_TABLE, sa.Column("trashed_by", sa.String(), nullable=True))


def downgrade() -> None:
    existing = _columns()
    if "trashed_by" in existing:
        op.drop_column(_TABLE, "trashed_by")
    if "trashed_at" in existing:
        op.drop_column(_TABLE, "trashed_at")
