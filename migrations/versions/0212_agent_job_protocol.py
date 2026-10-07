"""Durable agent job protocol: bindings, turn outcomes, delivery outbox

Revision ID: 0212_agent_job_protocol
Revises: 0205_merge_stored_result_bases
Create Date: 2026-10-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0212_agent_job_protocol"
down_revision: str | None = "0205_merge_stored_result_bases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_job_bindings",
        sa.Column("job_id", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column("chat_id", sa.String(), nullable=True),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("generation", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("state", sa.String(), server_default=sa.text("'not_started'"), nullable=False),
        sa.Column("owner_gateway", sa.String(), nullable=True),
        sa.Column("owner_lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_token", sa.String(), nullable=True),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint(
            "state IN ('not_started', 'dispatching', 'running', 'terminal')",
            name="ck_agent_job_bindings_state",
        ),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('done', 'failed', 'unknown')",
            name="ck_agent_job_bindings_outcome",
        ),
        sa.ForeignKeyConstraint(["job_id"], ["jobs.id"], name="fk_agent_job_bindings_job", ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("job_id"),
    )
    op.create_index("idx_agent_job_bindings_chat_state", "agent_job_bindings", ["chat_id", "state"], unique=False)
    op.create_index(
        "idx_agent_job_bindings_state_lease", "agent_job_bindings", ["state", "owner_lease_expires_at"], unique=False
    )
    op.create_index(
        "uq_agent_job_bindings_turn",
        "agent_job_bindings",
        ["chat_id", "turn_id"],
        unique=True,
        postgresql_where=sa.text("turn_id IS NOT NULL"),
    )
    op.create_table(
        "agent_turn_outcomes",
        sa.Column("chat_id", sa.String(), nullable=False),
        sa.Column("turn_id", sa.String(), nullable=False),
        sa.Column("job_id", sa.String(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("error_kind", sa.String(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("unattended_denials", sa.Integer(), nullable=True),
        sa.Column("unattended_denied_tool", sa.String(), nullable=True),
        sa.Column(
            "recorded_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint("kind IN ('final', 'interrupted', 'error')", name="ck_agent_turn_outcomes_kind"),
        sa.ForeignKeyConstraint(
            ["chat_id"], ["chat_sessions.id"], name="fk_agent_turn_outcomes_chat", ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("chat_id", "turn_id"),
    )
    op.create_index("idx_agent_turn_outcomes_job", "agent_turn_outcomes", ["job_id"], unique=False)
    op.create_table(
        "agent_job_deliveries",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("job_id", sa.String(), nullable=False),
        sa.Column("event_id", sa.String(), nullable=False),
        sa.Column("destination_type", sa.String(), nullable=False),
        sa.Column("destination_id", sa.String(), nullable=False),
        sa.Column("payload_json", sa.Text(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claim_token", sa.String(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "destination_type IN ('webhook', 'watch_relay')", name="ck_agent_job_deliveries_destination_type"
        ),
        sa.CheckConstraint("status IN ('pending', 'delivered', 'dead')", name="ck_agent_job_deliveries_status"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", "destination_type", "destination_id", name="uq_agent_job_deliveries_event"),
    )
    op.create_index("idx_agent_job_deliveries_due", "agent_job_deliveries", ["status", "next_attempt_at"], unique=False)
    op.create_index("idx_agent_job_deliveries_job", "agent_job_deliveries", ["job_id"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_agent_job_deliveries_job", table_name="agent_job_deliveries")
    op.drop_index("idx_agent_job_deliveries_due", table_name="agent_job_deliveries")
    op.drop_table("agent_job_deliveries")
    op.drop_index("idx_agent_turn_outcomes_job", table_name="agent_turn_outcomes")
    op.drop_table("agent_turn_outcomes")
    op.drop_index("uq_agent_job_bindings_turn", table_name="agent_job_bindings")
    op.drop_index("idx_agent_job_bindings_state_lease", table_name="agent_job_bindings")
    op.drop_index("idx_agent_job_bindings_chat_state", table_name="agent_job_bindings")
    op.drop_table("agent_job_bindings")
