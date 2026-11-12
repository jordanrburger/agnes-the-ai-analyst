from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0533_artifact_recent_opens"
down_revision: str | Sequence[str] | None = "0532_drop_required_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "artifact_recent_opens"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("last_opened_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("title_seen", sa.Text(), nullable=False),
        sa.Column("opened_share_id", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("user_id", "artifact_id"),
        sa.CheckConstraint("char_length(title_seen) <= 300", name="ck_artifact_recent_opens_title_len"),
    )
    op.create_index("ix_artifact_recent_opens_user_time", _TABLE, ["user_id", "last_opened_at", "artifact_id"])
    op.create_index("ix_artifact_recent_opens_time", _TABLE, ["last_opened_at"])
    op.create_index("ix_artifact_recent_opens_artifact", _TABLE, ["artifact_id"])
    op.add_column("user_preferences", sa.Column("recent_opens_retention_days", sa.Integer(), nullable=True))
    op.add_column("user_preferences", sa.Column("recent_opens_cleared_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        "ck_user_preferences_recent_opens_retention_days",
        "user_preferences",
        "recent_opens_retention_days IS NULL OR recent_opens_retention_days BETWEEN 1 AND 3650",
    )


def downgrade() -> None:
    op.drop_constraint("ck_user_preferences_recent_opens_retention_days", "user_preferences", type_="check")
    op.drop_column("user_preferences", "recent_opens_cleared_at")
    op.drop_column("user_preferences", "recent_opens_retention_days")
    op.drop_index("ix_artifact_recent_opens_artifact", table_name=_TABLE)
    op.drop_index("ix_artifact_recent_opens_time", table_name=_TABLE)
    op.drop_index("ix_artifact_recent_opens_user_time", table_name=_TABLE)
    op.drop_table(_TABLE)
