"""agent contacts and agent questions: who an agent may ask, and what it asked

Revision ID: 0359_agent_contacts_questions
Revises: 0358_agent_tasks
Create Date: 2026-10-19
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0359_agent_contacts_questions"
down_revision: str | Sequence[str] | None = "0358_agent_tasks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_contacts",
        sa.Column("agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("added_by_user_id", sa.String(), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("agent_id", "user_id"),
    )
    op.create_index("ix_agent_contacts_user", "agent_contacts", ["user_id"])

    op.create_table(
        "agent_questions",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("task_id", sa.String(), sa.ForeignKey("agent_tasks.id", ondelete="CASCADE"), nullable=False),
        sa.Column("agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("asked_by_run_id", sa.String(), nullable=False),
        sa.Column("addressee_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question_text", sa.Text(), nullable=False),
        sa.Column("tried_text", sa.Text(), nullable=False),
        sa.Column("timezone", sa.String(), server_default=sa.text("'UTC'"), nullable=False),
        sa.Column("addressee_message_id", sa.String(), nullable=True),
        sa.Column("owner_message_id", sa.String(), nullable=True),
        sa.Column("state", sa.String(), server_default=sa.text("'open'"), nullable=False),
        sa.Column("asked_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("remind_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("answered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("answer_text", sa.Text(), nullable=True),
        sa.Column("late_answer_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("late_answer_text", sa.Text(), nullable=True),
        sa.CheckConstraint("state IN ('open', 'answered', 'expired', 'cancelled')", name="ck_agent_questions_state"),
    )
    op.create_index("uq_agent_questions_run", "agent_questions", ["asked_by_run_id"], unique=True)
    op.create_index(
        "uq_agent_questions_one_open",
        "agent_questions",
        ["task_id"],
        unique=True,
        postgresql_where=sa.text("state = 'open'"),
    )
    op.create_index("ix_agent_questions_addressee", "agent_questions", ["addressee_user_id", "asked_at"])
    op.create_index("ix_agent_questions_message", "agent_questions", ["addressee_message_id"])
    op.create_index(
        "ix_agent_questions_open_deadlines",
        "agent_questions",
        ["remind_at", "expires_at"],
        postgresql_where=sa.text("state = 'open'"),
    )


def downgrade() -> None:
    op.drop_index("ix_agent_questions_open_deadlines", table_name="agent_questions")
    op.drop_index("ix_agent_questions_message", table_name="agent_questions")
    op.drop_index("ix_agent_questions_addressee", table_name="agent_questions")
    op.drop_index("uq_agent_questions_one_open", table_name="agent_questions")
    op.drop_index("uq_agent_questions_run", table_name="agent_questions")
    op.drop_table("agent_questions")
    op.drop_index("ix_agent_contacts_user", table_name="agent_contacts")
    op.drop_table("agent_contacts")
