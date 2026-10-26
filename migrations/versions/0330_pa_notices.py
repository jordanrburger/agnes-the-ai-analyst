"""personal agent notices: one notification per mention or share

Revision ID: 0330_pa_notices
Revises: 0329_pa_undecided_wakes
Create Date: 2026-10-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0330_pa_notices"
down_revision: str | Sequence[str] | None = "0329_pa_undecided_wakes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    if "personal_agent_notices" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "personal_agent_notices",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("event_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("mention_id", sa.String(), nullable=True),
        sa.Column("level", sa.String(), nullable=True),
        sa.Column("actor_user_id", sa.String(), nullable=True),
        sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'open'")),
        sa.Column("due_at", _TS, nullable=False),
        sa.Column("claimed_at", _TS, nullable=True),
        sa.Column("created_at", _TS, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint(_in("kind", ("mention", "share")), name="ck_personal_agent_notices_kind"),
        sa.CheckConstraint(
            _in("state", ("open", "agent", "fallback", "cancelled")), name="ck_personal_agent_notices_state"
        ),
        sa.UniqueConstraint("user_id", "event_id", name="uq_personal_agent_notices_event"),
    )
    op.create_index(
        "ix_personal_agent_notices_due",
        "personal_agent_notices",
        ["due_at"],
        postgresql_where=sa.text("state = 'open'"),
    )
    op.create_index("ix_personal_agent_notices_mention", "personal_agent_notices", ["mention_id"])


def downgrade() -> None:
    op.drop_table("personal_agent_notices")
