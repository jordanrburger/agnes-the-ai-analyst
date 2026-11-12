from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0394_assist_turn_outcome"
down_revision: str | Sequence[str] | None = "0393_usage_turn_days"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_editor_assist_spend"
_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    existing = {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}
    if "action" not in existing:
        op.add_column(_TABLE, sa.Column("action", sa.String(), nullable=True))
    if "from_comment" not in existing:
        op.add_column(_TABLE, sa.Column("from_comment", sa.Boolean(), nullable=True))
    if "proposal_at" not in existing:
        op.add_column(_TABLE, sa.Column("proposal_at", _TS, nullable=True))
    if "outcome" not in existing:
        op.add_column(_TABLE, sa.Column("outcome", sa.String(), nullable=True))
        op.create_check_constraint(
            "ck_artifact_editor_assist_spend_outcome",
            _TABLE,
            "outcome IS NULL OR outcome IN ('accepted', 'rejected')",
        )
    if "outcome_at" not in existing:
        op.add_column(_TABLE, sa.Column("outcome_at", _TS, nullable=True))


def downgrade() -> None:
    op.drop_constraint("ck_artifact_editor_assist_spend_outcome", _TABLE, type_="check")
    for column in ("outcome_at", "outcome", "proposal_at", "from_comment", "action"):
        op.drop_column(_TABLE, column)
