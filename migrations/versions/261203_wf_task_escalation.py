"""workflow_human_tasks: when an unanswered question is escalated and to whom

Revision ID: 261203_wf_task_escalation
Revises: 261203_wf_task_delivered
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261203_wf_task_escalation"
down_revision: str | Sequence[str] | None = "261203_wf_task_delivered"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


TABLE = "workflow_human_tasks"
MODE_CHECK = "ck_workflow_human_tasks_escalation_mode"
SECOND_PERSON_INDEX = "ix_workflow_human_tasks_escalated_to"


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("escalate_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("escalated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(TABLE, sa.Column("escalated_to_user_id", sa.String(), nullable=True))
    op.add_column(TABLE, sa.Column("escalation_mode", sa.String(), nullable=True))
    op.create_check_constraint(MODE_CHECK, TABLE, "escalation_mode IS NULL OR escalation_mode IN ('add', 'hand_over')")
    op.create_index(
        SECOND_PERSON_INDEX,
        TABLE,
        ["escalated_to_user_id"],
        postgresql_where=sa.text("state = 'open' AND escalated_to_user_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index(SECOND_PERSON_INDEX, table_name=TABLE)
    op.drop_constraint(MODE_CHECK, TABLE, type_="check")
    op.drop_column(TABLE, "escalation_mode")
    op.drop_column(TABLE, "escalated_to_user_id")
    op.drop_column(TABLE, "escalated_at")
    op.drop_column(TABLE, "escalate_at")
