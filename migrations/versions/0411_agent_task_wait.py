"""agent tasks: a run pauses its task until a later time and leaves itself a note

Revision ID: 0411_agent_task_wait
Revises: 0410_personal_agent_about
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0411_agent_task_wait"
down_revision: str | Sequence[str] | None = "0410_personal_agent_about"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_tasks", sa.Column("resume_note", sa.Text(), nullable=True))
    op.drop_constraint("ck_agent_task_runs_yield", "agent_task_runs", type_="check")
    op.create_check_constraint(
        "ck_agent_task_runs_yield",
        "agent_task_runs",
        "yield_kind IS NULL OR yield_kind IN ('ask', 'deliver', 'wait')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_agent_task_runs_yield", "agent_task_runs", type_="check")
    op.create_check_constraint(
        "ck_agent_task_runs_yield",
        "agent_task_runs",
        "yield_kind IS NULL OR yield_kind IN ('ask', 'deliver')",
    )
    op.drop_column("agent_tasks", "resume_note")
