from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0395_assist_followup"
down_revision: str | Sequence[str] | None = "0394_assist_turn_outcome"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_editor_assist_spend"


def upgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}
    if "followup" not in existing:
        op.add_column(_TABLE, sa.Column("followup", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column(_TABLE, "followup")
