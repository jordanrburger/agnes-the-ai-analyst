from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0661_agent_task_outside_origin"
down_revision: str | Sequence[str] | None = "0660_query_input_fingerprints"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_tasks", sa.Column("outside_origin", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_tasks", "outside_origin")
