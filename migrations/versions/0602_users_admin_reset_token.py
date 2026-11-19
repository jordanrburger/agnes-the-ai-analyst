from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0602_users_admin_reset_token"
down_revision: str | Sequence[str] | None = "0601_artifact_reader_drafts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("admin_reset_token", sa.String(), nullable=True))
    op.add_column("users", sa.Column("admin_reset_token_created", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "admin_reset_token_created")
    op.drop_column("users", "admin_reset_token")
