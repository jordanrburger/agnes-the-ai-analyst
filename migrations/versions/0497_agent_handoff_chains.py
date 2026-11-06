from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0497_agent_handoff_chains"
down_revision: str | None = "0496_retire_decision_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_STATES = "state IN ('working', 'done', 'failed', 'cancelled')"
NEW_STATES = "state IN ('awaiting_permission', 'working', 'done', 'failed', 'cancelled', 'denied')"


def upgrade() -> None:
    op.add_column("agent_handoffs", sa.Column("chain_id", sa.String(), nullable=True))
    op.add_column("agent_handoffs", sa.Column("chain_agent_ids", postgresql.JSONB(), nullable=True))
    op.add_column("agent_handoffs", sa.Column("permission_message_id", sa.String(), nullable=True))
    op.drop_constraint("ck_agent_handoffs_state", "agent_handoffs", type_="check")
    op.create_check_constraint("ck_agent_handoffs_state", "agent_handoffs", NEW_STATES)
    op.create_index("ix_agent_handoffs_chain", "agent_handoffs", ["chain_id", "created_at"])
    op.create_table(
        "agent_handoff_permissions",
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("from_agent_id", sa.String(), nullable=False),
        sa.Column("to_agent_id", sa.String(), nullable=False),
        sa.Column("allowed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("owner_user_id", "from_agent_id", "to_agent_id"),
    )


def downgrade() -> None:
    op.drop_table("agent_handoff_permissions")
    op.drop_index("ix_agent_handoffs_chain", table_name="agent_handoffs")
    op.execute("UPDATE agent_handoffs SET state = 'cancelled' WHERE state IN ('awaiting_permission', 'denied')")
    op.drop_constraint("ck_agent_handoffs_state", "agent_handoffs", type_="check")
    op.create_check_constraint("ck_agent_handoffs_state", "agent_handoffs", OLD_STATES)
    op.drop_column("agent_handoffs", "permission_message_id")
    op.drop_column("agent_handoffs", "chain_agent_ids")
    op.drop_column("agent_handoffs", "chain_id")
