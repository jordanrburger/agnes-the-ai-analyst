from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0526_artifact_live_cursors"
down_revision: str | Sequence[str] | None = "0525_artifact_owner_transfers"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "artifacts",
        sa.Column("live_cursors", sa.Boolean(), nullable=False, server_default=sa.text("true")),
    )
    op.add_column("user_preferences", sa.Column("artifact_live_cursors", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_user_preferences_artifact_live_cursors",
        "user_preferences",
        "artifact_live_cursors IN ('visible', 'hidden')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_user_preferences_artifact_live_cursors", "user_preferences", type_="check")
    op.drop_column("user_preferences", "artifact_live_cursors")
    op.drop_column("artifacts", "live_cursors")
