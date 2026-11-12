"""workflow_event_webhooks and workflow_event_outbox: one signed outbound URL per workflow and the durable run events queued for it.

Revision ID: 0419_workflow_event_webhooks
Revises: 0418_usage_turn_days_long_prompt
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0419_workflow_event_webhooks"
down_revision: str | Sequence[str] | None = "0418_usage_turn_days_long_prompt"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("CREATE SEQUENCE workflow_event_webhook_generation_seq")
    op.create_table(
        "workflow_event_webhooks",
        sa.Column("workflow_artifact_id", sa.String(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("secret_enc", sa.LargeBinary(), nullable=False),
        sa.Column("generation", sa.Integer(), server_default=sa.text("1"), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("consecutive_failures", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["workflow_artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("workflow_artifact_id"),
    )
    op.create_table(
        "workflow_run_event_sequences",
        sa.Column("root_run_id", sa.String(), nullable=False),
        sa.Column("last_sequence", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.ForeignKeyConstraint(["root_run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("root_run_id"),
    )
    op.create_table(
        "workflow_event_outbox",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("event_id", sa.String(), nullable=False),
        sa.Column("workflow_artifact_id", sa.String(), nullable=False),
        sa.Column("root_run_id", sa.String(), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("type", sa.String(), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("state", sa.String(), server_default=sa.text("'queued'"), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("claim_token", sa.String(), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column(
            "next_attempt_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("last_status", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('queued', 'delivered', 'dead', 'dropped')", name="ck_workflow_event_outbox_state"
        ),
        sa.CheckConstraint(
            "type IN ('workflow_run.started', 'workflow_run.waiting', 'workflow_run.finished')",
            name="ck_workflow_event_outbox_type",
        ),
        sa.ForeignKeyConstraint(["root_run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["workflow_artifact_id"], ["workflow_event_webhooks.workflow_artifact_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("event_id", name="uq_workflow_event_outbox_event"),
        sa.UniqueConstraint("root_run_id", "sequence", name="uq_workflow_event_outbox_sequence"),
    )
    op.create_index(
        "ix_workflow_event_outbox_due",
        "workflow_event_outbox",
        ["next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("state = 'queued'"),
    )
    op.create_index(
        "ix_workflow_event_outbox_artifact", "workflow_event_outbox", ["workflow_artifact_id", "state"], unique=False
    )


def downgrade() -> None:
    op.drop_index("ix_workflow_event_outbox_artifact", table_name="workflow_event_outbox")
    op.drop_index("ix_workflow_event_outbox_due", table_name="workflow_event_outbox")
    op.drop_table("workflow_event_outbox")
    op.drop_table("workflow_event_webhooks")
    op.drop_table("workflow_run_event_sequences")
    op.execute("DROP SEQUENCE workflow_event_webhook_generation_seq")
