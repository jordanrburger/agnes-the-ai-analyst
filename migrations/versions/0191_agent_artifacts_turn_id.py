from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0191_agent_artifacts_turn_id"
down_revision: str | None = "0190_artifact_content_systems"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("agent_artifacts", sa.Column("turn_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_artifacts", "turn_id")
