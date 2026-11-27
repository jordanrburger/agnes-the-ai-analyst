"""agent schedule proposals: applied in the owner's live turn, the revision the apply produced, undo

Revision ID: 0684_schedule_proposal_undo
Revises: 0683_chat_message_reactions
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0684_schedule_proposal_undo"
down_revision: str | Sequence[str] | None = "0683_chat_message_reactions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "agent_schedule_proposals"
_STATUS_CHECK = "ck_agent_schedule_proposals_status"
_NEW_STATUSES = "status IN ('pending', 'applied', 'declined', 'expired', 'superseded', 'undone')"
_OLD_STATUSES = "status IN ('pending', 'applied', 'declined', 'expired', 'superseded')"


def _columns() -> set[str]:
    return {c["name"] for c in sa.inspect(op.get_bind()).get_columns(_TABLE)}


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    existing = _columns()
    if "applied_revision" not in existing:
        op.add_column(_TABLE, sa.Column("applied_revision", sa.Integer(), nullable=True))
    if "applied_in_turn" not in existing:
        op.add_column(
            _TABLE, sa.Column("applied_in_turn", sa.Boolean(), nullable=False, server_default=sa.text("false"))
        )
    if "undone_at" not in existing:
        op.add_column(_TABLE, sa.Column("undone_at", sa.DateTime(timezone=True), nullable=True))
    op.drop_constraint(_STATUS_CHECK, _TABLE, type_="check")
    op.create_check_constraint(_STATUS_CHECK, _TABLE, _NEW_STATUSES)


def downgrade() -> None:
    op.drop_constraint(_STATUS_CHECK, _TABLE, type_="check")
    op.execute("UPDATE agent_schedule_proposals SET status = 'applied' WHERE status = 'undone'")
    op.create_check_constraint(_STATUS_CHECK, _TABLE, _OLD_STATUSES)
    op.drop_column(_TABLE, "undone_at")
    op.drop_column(_TABLE, "applied_in_turn")
    op.drop_column(_TABLE, "applied_revision")
