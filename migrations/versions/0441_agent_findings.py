"""session analysis: agent findings on session_topic_findings

Revision ID: 0441_agent_findings
Revises: 0440_agent_schedule_management
Create Date: 2026-10-26
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0441_agent_findings"
down_revision: str | Sequence[str] | None = "0440_agent_schedule_management"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = "session_topic_findings"
_OLD_KINDS = "kind IN ('low_success', 'recurring_missing_knowledge', 'repeated_teaching')"
_NEW_KINDS = "kind IN ('low_success', 'recurring_missing_knowledge', 'repeated_teaching', 'agent_low_success')"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=True),
    )
    op.add_column(_TABLE, sa.Column("qualification", postgresql.JSONB(), nullable=True))
    op.alter_column(_TABLE, "node_id", existing_type=sa.String(), nullable=True)
    op.drop_constraint("ck_session_topic_findings_kind", _TABLE, type_="check")
    op.create_check_constraint("ck_session_topic_findings_kind", _TABLE, _NEW_KINDS)
    op.create_check_constraint("ck_session_topic_findings_subject", _TABLE, "(node_id IS NULL) <> (agent_id IS NULL)")
    op.create_check_constraint(
        "ck_session_topic_findings_agent_kind", _TABLE, "(kind = 'agent_low_success') = (agent_id IS NOT NULL)"
    )
    op.create_index(
        "ux_session_topic_findings_agent_open",
        _TABLE,
        ["agent_id", "kind"],
        unique=True,
        postgresql_where=sa.text("status = 'open' AND agent_id IS NOT NULL"),
    )
    op.create_index("ix_session_topic_findings_agent_kind", _TABLE, ["agent_id", "kind", "detected_at"])


def downgrade() -> None:
    op.execute(sa.text(f"DELETE FROM {_TABLE} WHERE agent_id IS NOT NULL"))
    op.drop_index("ix_session_topic_findings_agent_kind", table_name=_TABLE)
    op.drop_index("ux_session_topic_findings_agent_open", table_name=_TABLE)
    op.drop_constraint("ck_session_topic_findings_agent_kind", _TABLE, type_="check")
    op.drop_constraint("ck_session_topic_findings_subject", _TABLE, type_="check")
    op.drop_constraint("ck_session_topic_findings_kind", _TABLE, type_="check")
    op.create_check_constraint("ck_session_topic_findings_kind", _TABLE, _OLD_KINDS)
    op.alter_column(_TABLE, "node_id", existing_type=sa.String(), nullable=False)
    op.drop_column(_TABLE, "qualification")
    op.drop_column(_TABLE, "agent_id")
