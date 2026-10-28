"""workflow_triggers, workflow_trigger_deliveries and workflow_run_inputs: a signed inbound webhook that starts a live workflow run.

Revision ID: 0420_workflow_webhook_trigger
Revises: 0419_workflow_event_webhooks
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0420_workflow_webhook_trigger"
down_revision: str | Sequence[str] | None = "0419_workflow_event_webhooks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_workflow_runs_trigger_kind", "workflow_runs", type_="check")
    op.create_check_constraint(
        "ck_workflow_runs_trigger_kind",
        "workflow_runs",
        "trigger_kind IN ('manual', 'schedule', 'nested', 'rerun', 'webhook')",
    )
    op.execute("CREATE SEQUENCE workflow_trigger_generation_seq")
    op.create_table(
        "workflow_triggers",
        sa.Column("workflow_artifact_id", sa.String(), nullable=False),
        sa.Column("secret_enc", sa.LargeBinary(), nullable=False),
        sa.Column("generation", sa.BigInteger(), nullable=False),
        sa.Column("provider", sa.String(), server_default=sa.text("'agnes'"), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("armed_by", sa.String(), nullable=False),
        sa.Column("armed_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("rate_limit_per_hour", sa.Integer(), server_default=sa.text("60"), nullable=False),
        sa.Column("max_concurrent_runs", sa.Integer(), server_default=sa.text("3"), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.CheckConstraint("provider IN ('agnes', 'github', 'linear')", name="ck_workflow_triggers_provider"),
        sa.CheckConstraint("rate_limit_per_hour BETWEEN 1 AND 10000", name="ck_workflow_triggers_rate"),
        sa.CheckConstraint("max_concurrent_runs BETWEEN 1 AND 50", name="ck_workflow_triggers_concurrency"),
        sa.ForeignKeyConstraint(["workflow_artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("workflow_artifact_id"),
    )
    op.create_table(
        "workflow_trigger_deliveries",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("workflow_artifact_id", sa.String(), nullable=False),
        sa.Column("dedupe_key", sa.String(), nullable=True),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("run_id", sa.String(), nullable=True),
        sa.Column(
            "received_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "outcome IN ('accepted', 'ignored', 'duplicate', 'rate_limited', 'rejected')",
            name="ck_workflow_trigger_deliveries_outcome",
        ),
        sa.ForeignKeyConstraint(["workflow_artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["run_id"], ["workflow_runs.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workflow_artifact_id", "dedupe_key", name="uq_workflow_trigger_deliveries_key"),
    )
    op.create_index(
        "ix_workflow_trigger_deliveries_window",
        "workflow_trigger_deliveries",
        ["workflow_artifact_id", "received_at"],
        unique=False,
    )
    op.create_table(
        "workflow_run_inputs",
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("input", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id"),
    )


def downgrade() -> None:
    op.drop_table("workflow_run_inputs")
    op.drop_index("ix_workflow_trigger_deliveries_window", table_name="workflow_trigger_deliveries")
    op.drop_table("workflow_trigger_deliveries")
    op.drop_table("workflow_triggers")
    op.execute("DROP SEQUENCE workflow_trigger_generation_seq")
    op.execute("DELETE FROM workflow_runs WHERE trigger_kind = 'webhook'")
    op.drop_constraint("ck_workflow_runs_trigger_kind", "workflow_runs", type_="check")
    op.create_check_constraint(
        "ck_workflow_runs_trigger_kind",
        "workflow_runs",
        "trigger_kind IN ('manual', 'schedule', 'nested', 'rerun')",
    )
