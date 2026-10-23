from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0389_artifact_editor_assist_spend"
down_revision: str | Sequence[str] | None = "0388_ops_export_state"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    if "artifact_editor_assist_spend" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "artifact_editor_assist_spend",
        sa.Column("attempt_id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("working_copy_id", sa.String(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("reserved_usd", sa.Numeric(12, 6), nullable=False),
        sa.Column("actual_usd", sa.Numeric(12, 6), nullable=True),
        sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'reserved'")),
        sa.Column("created_at", _TS, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("settled_at", _TS, nullable=True),
        sa.CheckConstraint(
            "state IN ('reserved', 'settled', 'released', 'unknown')",
            name="ck_artifact_editor_assist_spend_state",
        ),
    )
    op.create_index("ix_artifact_editor_assist_spend_user_day", "artifact_editor_assist_spend", ["user_id", "day"])


def downgrade() -> None:
    op.drop_index("ix_artifact_editor_assist_spend_user_day", table_name="artifact_editor_assist_spend")
    op.drop_table("artifact_editor_assist_spend")
