"""Replay of an earlier workflow run as a test run

Revision ID: 0423_workflow_replay
Revises: 0422_mcp_source_instructions
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0423_workflow_replay"
down_revision: str | Sequence[str] | None = "0422_mcp_source_instructions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("workflow_runs", sa.Column("replayed_from_run_id", sa.String(), nullable=True))
    op.add_column("workflow_runs", sa.Column("replay_context", postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.create_foreign_key(
        "fk_workflow_runs_replayed_from",
        "workflow_runs",
        "workflow_runs",
        ["replayed_from_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_check_constraint(
        "ck_workflow_runs_replayed_test", "workflow_runs", "replayed_from_run_id IS NULL OR mode = 'test'"
    )
    op.create_check_constraint(
        "ck_workflow_runs_replay_context_test", "workflow_runs", "replay_context IS NULL OR mode = 'test'"
    )
    op.drop_constraint("ck_workflow_runs_trigger_kind", "workflow_runs", type_="check")
    op.create_check_constraint(
        "ck_workflow_runs_trigger_kind",
        "workflow_runs",
        "trigger_kind IN ('manual', 'schedule', 'nested', 'rerun', 'webhook', 'replay')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM workflow_runs WHERE trigger_kind = 'replay'")
    op.drop_constraint("ck_workflow_runs_trigger_kind", "workflow_runs", type_="check")
    op.create_check_constraint(
        "ck_workflow_runs_trigger_kind",
        "workflow_runs",
        "trigger_kind IN ('manual', 'schedule', 'nested', 'rerun', 'webhook')",
    )
    op.drop_constraint("ck_workflow_runs_replay_context_test", "workflow_runs", type_="check")
    op.drop_constraint("ck_workflow_runs_replayed_test", "workflow_runs", type_="check")
    op.drop_constraint("fk_workflow_runs_replayed_from", "workflow_runs", type_="foreignkey")
    op.drop_column("workflow_runs", "replay_context")
    op.drop_column("workflow_runs", "replayed_from_run_id")
