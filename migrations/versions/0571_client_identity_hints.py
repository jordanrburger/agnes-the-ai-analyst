from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0571_client_identity_hints"
down_revision: str | None = "0570_artifact_composed_parts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("client_identities", sa.Column("hint_user_email", sa.String(), nullable=True))
    op.add_column("client_identities", sa.Column("hint_agnes_user", sa.String(), nullable=True))
    op.add_column("client_identities", sa.Column("hint_seen_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("client_identities", "hint_seen_at")
    op.drop_column("client_identities", "hint_agnes_user")
    op.drop_column("client_identities", "hint_user_email")
