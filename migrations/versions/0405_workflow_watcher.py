"""Workflow watcher: watch items and the failure streak reset

Revision ID: 0405_workflow_watcher
Revises: 0404_workflows_updated_at_index
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0405_workflow_watcher"
down_revision: str | Sequence[str] | None = "0404_workflows_updated_at_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workflows", sa.Column("failure_streak_reset_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "workflow_watch_items",
        sa.Column("run_id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("outcome", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.Column("handled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("batch_key", sa.String(), nullable=True),
        sa.Column("last_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "last_seen_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("seen_error", sa.String(), server_default="", nullable=False),
        sa.Column("generation", sa.Integer(), server_default="1", nullable=False),
        sa.CheckConstraint(
            "outcome IN ('failed', 'blocked', 'outcome_unknown')", name="ck_workflow_watch_items_outcome"
        ),
        sa.ForeignKeyConstraint(["run_id"], ["workflow_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["artifact_id"], ["workflows.artifact_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("run_id"),
    )
    op.create_index("ix_workflow_watch_items_artifact", "workflow_watch_items", ["artifact_id"], unique=False)
    op.create_index(
        "ix_workflow_watch_items_open",
        "workflow_watch_items",
        ["created_at"],
        unique=False,
        postgresql_where=sa.text("handled_at IS NULL"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_workflow_watch_items_open", table_name="workflow_watch_items", postgresql_where=sa.text("handled_at IS NULL")
    )
    op.drop_index("ix_workflow_watch_items_artifact", table_name="workflow_watch_items")
    op.drop_table("workflow_watch_items")
    op.drop_column("workflows", "failure_streak_reset_at")
