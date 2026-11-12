from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0399_client_sessions_folder"
down_revision: str | None = "0398_agent_instruction_revisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("client_sessions", sa.Column("folder", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("client_sessions", "folder")
