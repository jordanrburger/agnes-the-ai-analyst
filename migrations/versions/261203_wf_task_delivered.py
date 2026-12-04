"""workflow_human_tasks: the state of a message that asks for no answer

Revision ID: 261203_wf_task_delivered
Revises: 0732_agent_flag_details
Create Date: 2026-12-03
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "261203_wf_task_delivered"
down_revision: str | Sequence[str] | None = "0732_agent_flag_details"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


TABLE = "workflow_human_tasks"
NAME = "ck_workflow_human_tasks_state"
BEFORE = "state IN ('open', 'answered', 'expired', 'cancelled')"
AFTER = "state IN ('open', 'answered', 'expired', 'cancelled', 'delivered')"


KEPT = "261203_wf_task_delivered"


def upgrade() -> None:
    op.drop_constraint(NAME, TABLE, type_="check")
    op.create_check_constraint(NAME, TABLE, AFTER)
    op.execute(
        "UPDATE workflow_human_tasks SET state = 'delivered', idempotency_key = NULL "
        f"WHERE state = 'cancelled' AND idempotency_key = '{KEPT}'"
    )


def downgrade() -> None:
    op.execute(
        f"UPDATE workflow_human_tasks SET state = 'cancelled', idempotency_key = '{KEPT}' WHERE state = 'delivered'"
    )
    op.drop_constraint(NAME, TABLE, type_="check")
    op.create_check_constraint(NAME, TABLE, BEFORE)
