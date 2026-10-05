from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0198_client_sessions_identity_ix"
down_revision: str | None = "0197_client_sessions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_client_sessions_identity", "client_sessions", ["identity_id"])


def downgrade() -> None:
    op.drop_index("ix_client_sessions_identity", table_name="client_sessions")
