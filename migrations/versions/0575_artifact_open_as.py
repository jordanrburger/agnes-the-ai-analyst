from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0575_artifact_open_as"
down_revision: str | None = "0574_resolve_stale_review_holds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "artifacts",
        sa.Column("open_as", sa.String(), nullable=False, server_default=sa.text("'viewer'")),
    )
    op.create_check_constraint("ck_artifacts_open_as", "artifacts", "open_as IN ('viewer', 'full_page')")


def downgrade() -> None:
    op.drop_constraint("ck_artifacts_open_as", "artifacts", type_="check")
    op.drop_column("artifacts", "open_as")
