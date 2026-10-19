"""agent tasks: one task per subject an agent works on, and the runs that worked on it

Revision ID: 0358_agent_tasks
Revises: 0357_agent_pauses
Create Date: 2026-10-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0358_agent_tasks"
down_revision: str | Sequence[str] | None = "0357_agent_pauses"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_tasks",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("subject_id", sa.String(length=200), nullable=False),
        sa.Column("subject_label", sa.String(), nullable=False),
        sa.Column("topic_session_id", sa.String(), nullable=False),
        sa.Column("state", sa.String(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("origin_prompt", sa.Text(), nullable=False),
        sa.Column("failures", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("dispatch_generation", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("result_message_id", sa.String(), nullable=True),
        sa.Column("end_code", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('queued', 'running', 'waiting_for_answer', 'done', 'failed', 'cancelled')",
            name="ck_agent_tasks_state",
        ),
    )
    op.create_index(
        "uq_agent_tasks_open_subject",
        "agent_tasks",
        ["agent_id", "subject_id"],
        unique=True,
        postgresql_where=sa.text("state IN ('queued', 'running', 'waiting_for_answer')"),
    )
    op.create_index(
        "uq_agent_tasks_one_running",
        "agent_tasks",
        ["agent_id"],
        unique=True,
        postgresql_where=sa.text("state = 'running'"),
    )
    op.create_index("uq_agent_tasks_result_message", "agent_tasks", ["result_message_id"], unique=True)
    op.create_index(
        "ix_agent_tasks_sweep",
        "agent_tasks",
        ["state", "next_attempt_at"],
        postgresql_where=sa.text("state IN ('queued', 'running')"),
    )
    op.create_index("ix_agent_tasks_topic", "agent_tasks", ["topic_session_id"])
    op.create_index("ix_agent_tasks_agent_subject", "agent_tasks", ["agent_id", "subject_id", "created_at"])

    op.create_table(
        "agent_task_runs",
        sa.Column("run_id", sa.String(), primary_key=True),
        sa.Column("task_id", sa.String(), sa.ForeignKey("agent_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("bound_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("yielded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("yield_kind", sa.String(), nullable=True),
        sa.Column("yield_receipt", sa.Text(), nullable=True),
        sa.UniqueConstraint("task_id", "generation", name="uq_agent_task_runs_generation"),
        sa.CheckConstraint("yield_kind IS NULL OR yield_kind IN ('ask', 'deliver')", name="ck_agent_task_runs_yield"),
    )


def downgrade() -> None:
    op.drop_table("agent_task_runs")
    op.drop_index("ix_agent_tasks_agent_subject", table_name="agent_tasks")
    op.drop_index("ix_agent_tasks_topic", table_name="agent_tasks")
    op.drop_index("ix_agent_tasks_sweep", table_name="agent_tasks")
    op.drop_index("uq_agent_tasks_result_message", table_name="agent_tasks")
    op.drop_index("uq_agent_tasks_one_running", table_name="agent_tasks")
    op.drop_index("uq_agent_tasks_open_subject", table_name="agent_tasks")
    op.drop_table("agent_tasks")
