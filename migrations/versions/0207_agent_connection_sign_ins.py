from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0207_agent_connection_sign_ins"
down_revision: str | None = "0206_grant_requirement_default"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_connection_sign_ins",
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("source_id", sa.String(), nullable=False),
        sa.Column("mode", sa.String(), nullable=False),
        sa.Column("set_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("set_by", sa.String(), nullable=False),
        sa.PrimaryKeyConstraint("agent_id", "source_id"),
        sa.CheckConstraint("mode IN ('owner', 'owner_only')", name="ck_agent_connection_sign_ins_mode"),
    )


def downgrade() -> None:
    op.drop_table("agent_connection_sign_ins")
