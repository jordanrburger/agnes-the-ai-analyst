"""agent exchanges and handoffs: questions between people's agents in Agent Channels, and work one agent hands to another of the same owner

Revision ID: 0409_agent_exchanges
Revises: 0408_session_events_ref_idx
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0409_agent_exchanges"
down_revision: str | Sequence[str] | None = "0408_session_events_ref_idx"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE agent_tasks ADD COLUMN IF NOT EXISTS resume_note TEXT")
    op.execute("ALTER TABLE agent_task_runs DROP CONSTRAINT IF EXISTS ck_agent_task_runs_yield")
    op.create_check_constraint(
        "ck_agent_task_runs_yield",
        "agent_task_runs",
        "yield_kind IS NULL OR yield_kind IN ('ask', 'deliver', 'wait')",
    )
    op.add_column("chat_channel_messages", sa.Column("agent_id", sa.String(), nullable=True))
    op.create_table(
        "agent_exchange_policies",
        sa.Column("owner_user_id", sa.String(), primary_key=True),
        sa.Column("agent_id", sa.String(), sa.ForeignKey("agents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("accept_from", sa.String(), server_default=sa.text("'everyone'"), nullable=False),
        sa.Column("allowed_emails", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("consult_agent_ids", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("rules", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("updated_by", sa.String(), nullable=True),
        sa.Column("approval", sa.String(), server_default=sa.text("'always'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("accept_from IN ('everyone', 'listed')", name="ck_agent_exchange_policies_accept_from"),
        sa.CheckConstraint("approval IN ('always', 'when_needed')", name="ck_agent_exchange_policies_approval"),
    )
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
        sa.CheckConstraint("origin IN ('chat', 'channel', 'unattended')", name="ck_agent_handoffs_origin"),
        sa.CheckConstraint("state IN ('working', 'done', 'failed', 'cancelled')", name="ck_agent_handoffs_state"),
    )
    op.create_index("ix_agent_handoffs_from_agent", "agent_handoffs", ["from_agent_id", "created_at"])
    op.create_index("ix_agent_handoffs_owner", "agent_handoffs", ["owner_user_id", "created_at"])
    op.create_index(
        "ix_agent_handoffs_working",
        "agent_handoffs",
        ["to_task_id"],
        postgresql_where=sa.text("state = 'working'"),
    )


def downgrade() -> None:
    op.execute("UPDATE agent_task_runs SET yield_kind = 'deliver' WHERE yield_kind = 'wait'")
    op.drop_constraint("ck_agent_task_runs_yield", "agent_task_runs", type_="check")
    op.create_check_constraint(
        "ck_agent_task_runs_yield",
        "agent_task_runs",
        "yield_kind IS NULL OR yield_kind IN ('ask', 'deliver')",
    )
    op.execute("ALTER TABLE agent_tasks DROP COLUMN IF EXISTS resume_note")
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
    op.drop_table("agent_exchange_policies")
    op.drop_column("chat_channel_messages", "agent_id")
