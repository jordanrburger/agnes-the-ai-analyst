from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0465_agent_exchange_approval"
down_revision: str | Sequence[str] | None = ("0463_agent_exchanges", "0464_ops_turn_outcomes")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_exchanges", sa.Column("approval", sa.String(), nullable=True))
    op.execute(
        "UPDATE agent_exchanges e SET approval = p.approval FROM agent_exchange_policies p "
        "WHERE p.owner_user_id = e.answerer_user_id AND e.approval IS NULL AND p.updated_at <= e.created_at"
    )


def downgrade() -> None:
    op.drop_column("agent_exchanges", "approval")
