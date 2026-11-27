"""drop the agent exchange, agent handoff and thread watch tables

Revision ID: 0686_drop_agent_messaging
Revises: 0685_data_apps_asleep_since
Create Date: 2026-11-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0686_drop_agent_messaging"
down_revision: str | Sequence[str] | None = "0685_data_apps_asleep_since"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_OPEN_TASK_STATES = "('queued', 'running', 'waiting_for_answer')"

_SETTLE_TASKS = f"""
UPDATE agent_tasks SET state = 'cancelled', end_code = 'messaging_retired', finished_at = now(), updated_at = now()
WHERE state IN {_OPEN_TASK_STATES} AND (
    left(subject_id, 8) = 'handoff:'
    OR left(subject_id, 13) = 'handoff-wait:'
    OR left(subject_id, 13) = 'agent-thread:'
    OR id IN (
        SELECT from_task_id FROM agent_handoffs
        WHERE from_task_id IS NOT NULL AND state IN ('awaiting_permission', 'working')
    )
    OR id IN (
        SELECT to_task_id FROM agent_handoffs
        WHERE to_task_id IS NOT NULL AND state IN ('awaiting_permission', 'working')
    )
    OR id IN (
        SELECT answer_task_id FROM agent_exchanges
        WHERE answer_task_id IS NOT NULL AND state IN ('asked', 'proposed', 'sent')
    )
    OR (
        state = 'queued' AND next_attempt_at > now() AND id IN (
            SELECT task_id FROM agent_thread_watches
            WHERE task_id IS NOT NULL AND fired_at IS NULL AND expires_at > now()
        )
    )
)
"""

_WITHDRAW_QUESTIONS = """
WITH withdrawn AS (
    UPDATE agent_questions SET state = 'cancelled'
    WHERE state = 'open' AND task_id IN (SELECT id FROM agent_tasks WHERE end_code = 'messaging_retired')
    RETURNING id
)
UPDATE notifications SET resolved_at = now(), resolution = 'Withdrawn'
WHERE kind = 'agent_question' AND target_type = 'agent_question' AND resolved_at IS NULL
    AND target_id IN (SELECT id FROM withdrawn)
"""


def upgrade() -> None:
    op.execute(sa.text(_SETTLE_TASKS))
    op.execute(sa.text(_WITHDRAW_QUESTIONS))
    op.drop_table("agent_handoff_permissions")
    op.drop_index("ix_agent_handoffs_chain", table_name="agent_handoffs")
    op.drop_index("ix_agent_handoffs_working", table_name="agent_handoffs")
    op.drop_index("ix_agent_handoffs_owner", table_name="agent_handoffs")
    op.drop_index("ix_agent_handoffs_from_agent", table_name="agent_handoffs")
    op.drop_table("agent_handoffs")
    op.drop_index("ix_agent_thread_watches_open", table_name="agent_thread_watches")
    op.drop_table("agent_thread_watches")
    op.drop_index("ix_agent_exchanges_checkin_at", table_name="agent_exchanges")
    op.drop_index("ix_agent_exchanges_task", table_name="agent_exchanges")
    op.drop_index("ix_agent_exchanges_approval", table_name="agent_exchanges")
    op.drop_index("ix_agent_exchanges_asker", table_name="agent_exchanges")
    op.drop_index("ix_agent_exchanges_thread", table_name="agent_exchanges")
    op.drop_table("agent_exchanges")
    op.drop_table("agent_channels")
    op.drop_column("agent_tasks", "arrived_note")


def downgrade() -> None:
    op.add_column("agent_tasks", sa.Column("arrived_note", sa.Text(), nullable=True))
    op.create_table(
        "agent_channels",
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("user_low", sa.String(), nullable=False),
        sa.Column("user_high", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.UniqueConstraint("user_low", "user_high", name="uq_agent_channels_pair"),
    )
    op.create_table(
        "agent_exchanges",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("channel_id", sa.String(), sa.ForeignKey("chat_channels.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "thread_id", sa.String(), sa.ForeignKey("chat_channel_threads.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("question_message_id", sa.String(), nullable=True),
        sa.Column("asker_agent_id", sa.String(), nullable=False),
        sa.Column("asker_user_id", sa.String(), nullable=False),
        sa.Column("answerer_agent_id", sa.String(), nullable=False),
        sa.Column("answerer_user_id", sa.String(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("why", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("state", sa.String(), nullable=False),
        sa.Column("answer_task_id", sa.String(), nullable=True),
        sa.Column("draft", sa.Text(), nullable=True),
        sa.Column("reasoning", sa.Text(), nullable=True),
        sa.Column("consulted", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("approval_question_id", sa.String(), nullable=True),
        sa.Column("reply_message_id", sa.String(), nullable=True),
        sa.Column("options", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("asker_session_id", sa.String(), nullable=True),
        sa.Column("checkin_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("checkins", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("approval", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "state IN ('asked', 'proposed', 'sent', 'answered', 'declined', 'cancelled')",
            name="ck_agent_exchanges_state",
        ),
    )
    op.create_index("ix_agent_exchanges_thread", "agent_exchanges", ["thread_id", "created_at"])
    op.create_index("ix_agent_exchanges_asker", "agent_exchanges", ["asker_agent_id", "created_at"])
    op.create_index("ix_agent_exchanges_approval", "agent_exchanges", ["approval_question_id"])
    op.create_index("ix_agent_exchanges_task", "agent_exchanges", ["answer_task_id"])
    op.create_index(
        "ix_agent_exchanges_checkin_at",
        "agent_exchanges",
        ["checkin_at"],
        postgresql_where=sa.text("checkin_at IS NOT NULL"),
    )
    op.create_table(
        "agent_thread_watches",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column(
            "thread_id", sa.String(), sa.ForeignKey("chat_channel_threads.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("task_id", sa.String(), nullable=True),
        sa.Column("after_seq", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("fired_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_agent_thread_watches_open",
        "agent_thread_watches",
        ["thread_id"],
        postgresql_where=sa.text("fired_at IS NULL"),
    )
    op.create_table(
        "agent_handoffs",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("from_agent_id", sa.String(), nullable=False),
        sa.Column("to_agent_id", sa.String(), nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("goal", sa.Text(), nullable=False),
        sa.Column("context", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("parent_session_id", sa.String(), nullable=True),
        sa.Column("from_run_id", sa.String(), nullable=True),
        sa.Column("from_task_id", sa.String(), nullable=True),
        sa.Column("to_task_id", sa.String(), nullable=True),
        sa.Column("topic_session_id", sa.String(), nullable=True),
        sa.Column("state", sa.String(), server_default=sa.text("'working'"), nullable=False),
        sa.Column("result_message_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("chain_id", sa.String(), nullable=True),
        sa.Column("chain_agent_ids", JSONB(), nullable=True),
        sa.Column("permission_message_id", sa.String(), nullable=True),
        sa.CheckConstraint("origin IN ('chat', 'channel', 'unattended')", name="ck_agent_handoffs_origin"),
        sa.CheckConstraint(
            "state IN ('awaiting_permission', 'working', 'done', 'failed', 'cancelled', 'denied')",
            name="ck_agent_handoffs_state",
        ),
    )
    op.create_index("ix_agent_handoffs_from_agent", "agent_handoffs", ["from_agent_id", "created_at"])
    op.create_index("ix_agent_handoffs_owner", "agent_handoffs", ["owner_user_id", "created_at"])
    op.create_index(
        "ix_agent_handoffs_working",
        "agent_handoffs",
        ["to_task_id"],
        postgresql_where=sa.text("state = 'working'"),
    )
    op.create_index("ix_agent_handoffs_chain", "agent_handoffs", ["chain_id", "created_at"])
    op.create_table(
        "agent_handoff_permissions",
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("from_agent_id", sa.String(), nullable=False),
        sa.Column("to_agent_id", sa.String(), nullable=False),
        sa.Column("allowed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("owner_user_id", "from_agent_id", "to_agent_id"),
    )
