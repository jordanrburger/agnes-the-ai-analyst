from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0549_computer_held_profile"
down_revision: str | Sequence[str] | None = "0548_artifact_comment_asset_refs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("computers", sa.Column("held_profile", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("computers", "held_profile")
