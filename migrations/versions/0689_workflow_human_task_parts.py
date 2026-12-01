"""workflow human tasks: the task split into text and labelled values, kept as the person saw it

Revision ID: 0689_workflow_human_task_parts
Revises: 0688_schedule_proposal_undo
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0689_workflow_human_task_parts"
down_revision: str | Sequence[str] | None = "0688_schedule_proposal_undo"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "workflow_human_tasks",
        sa.Column("task_parts", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("workflow_human_tasks", "task_parts")
