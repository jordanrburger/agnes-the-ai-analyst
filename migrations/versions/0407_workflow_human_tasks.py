"""workflow human tasks: a person step waits for an answer from the named person

Revision ID: 0407_workflow_human_tasks
Revises: 0406_workflow_budget_checked_at
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0407_workflow_human_tasks"
down_revision: str | Sequence[str] | None = "0406_workflow_budget_checked_at"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workflow_human_tasks",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("root_run_id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("step_run_id", sa.String(), nullable=False),
        sa.Column("step_name", sa.String(), nullable=False),
        sa.Column("assignee_user_id", sa.String(), nullable=False),
        sa.Column("authority_epoch", sa.Integer(), nullable=False),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("output_schema", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("schema_digest", sa.String(), nullable=False),
        sa.Column("state", sa.String(), server_default=sa.text("'open'"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answer", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("answered_by_user_id", sa.String(), nullable=True),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint(
            "(state = 'answered') = (answered_at IS NOT NULL)", name="ck_workflow_human_tasks_answered"
        ),
        sa.CheckConstraint(
            "state IN ('open', 'answered', 'expired', 'cancelled')", name="ck_workflow_human_tasks_state"
        ),
        sa.ForeignKeyConstraint(["root_run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["step_run_id"], ["workflow_step_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("step_run_id", name="uq_workflow_human_tasks_step"),
    )
    op.create_index(
        "ix_workflow_human_tasks_assignee", "workflow_human_tasks", ["assignee_user_id", "state"], unique=False
    )
    op.create_index("ix_workflow_human_tasks_root", "workflow_human_tasks", ["root_run_id", "state"], unique=False)
    op.create_index(
        "ix_workflow_human_tasks_expiry",
        "workflow_human_tasks",
        ["expires_at"],
        unique=False,
        postgresql_where=sa.text("state = 'open'"),
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_human_tasks_expiry", table_name="workflow_human_tasks")
    op.drop_index("ix_workflow_human_tasks_root", table_name="workflow_human_tasks")
    op.drop_index("ix_workflow_human_tasks_assignee", table_name="workflow_human_tasks")
    op.drop_table("workflow_human_tasks")
