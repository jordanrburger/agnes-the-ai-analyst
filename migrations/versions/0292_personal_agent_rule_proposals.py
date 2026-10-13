"""personal agent rule proposals

Revision ID: 0292_personal_agent_rule_proposals
Revises: 0291_personal_agent_wake_starts
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0292_personal_agent_rule_proposals"
down_revision: str | Sequence[str] | None = "0291_personal_agent_wake_starts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATES = ("proposed", "active", "rejected", "applied")
_ACTIONS = ("set", "remove")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("personal_agent_rules")}
    if "state" in columns:
        return
    op.add_column(
        "personal_agent_rules", sa.Column("state", sa.String(), nullable=False, server_default=sa.text("'active'"))
    )
    op.add_column(
        "personal_agent_rules", sa.Column("action", sa.String(), nullable=False, server_default=sa.text("'set'"))
    )
    op.add_column("personal_agent_rules", sa.Column("replaces_id", sa.String(), nullable=True))
    op.add_column("personal_agent_rules", sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint("ck_personal_agent_rules_state", "personal_agent_rules", _in("state", _STATES))
    op.create_check_constraint("ck_personal_agent_rules_action", "personal_agent_rules", _in("action", _ACTIONS))
    op.drop_index("ix_personal_agent_rules_user_live", table_name="personal_agent_rules")
    op.create_index(
        "ix_personal_agent_rules_user_live",
        "personal_agent_rules",
        ["user_id"],
        postgresql_where=sa.text("superseded_at IS NULL AND state = 'active'"),
    )
    op.create_index(
        "ix_personal_agent_rules_user_proposed",
        "personal_agent_rules",
        ["user_id"],
        postgresql_where=sa.text("state = 'proposed'"),
    )


def downgrade() -> None:
    op.drop_index("ix_personal_agent_rules_user_proposed", table_name="personal_agent_rules")
    op.drop_index("ix_personal_agent_rules_user_live", table_name="personal_agent_rules")
    op.create_index(
        "ix_personal_agent_rules_user_live",
        "personal_agent_rules",
        ["user_id"],
        postgresql_where=sa.text("superseded_at IS NULL"),
    )
    op.drop_constraint("ck_personal_agent_rules_action", "personal_agent_rules", type_="check")
    op.drop_constraint("ck_personal_agent_rules_state", "personal_agent_rules", type_="check")
    for column in ("decided_at", "replaces_id", "action", "state"):
        op.drop_column("personal_agent_rules", column)
