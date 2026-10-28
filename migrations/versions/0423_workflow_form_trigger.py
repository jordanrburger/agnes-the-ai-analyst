"""A workflow run can start from a form

Revision ID: 0423_workflow_form_trigger
Revises: 0422_mcp_source_instructions
Create Date: 2026-10-28
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0423_workflow_form_trigger"
down_revision: str | Sequence[str] | None = "0422_mcp_source_instructions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_workflow_runs_trigger_kind", "workflow_runs", type_="check")
    op.create_check_constraint(
        "ck_workflow_runs_trigger_kind",
        "workflow_runs",
        "trigger_kind IN ('manual', 'schedule', 'nested', 'rerun', 'webhook', 'form')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM workflow_runs WHERE trigger_kind = 'form'")
    op.drop_constraint("ck_workflow_runs_trigger_kind", "workflow_runs", type_="check")
    op.create_check_constraint(
        "ck_workflow_runs_trigger_kind",
        "workflow_runs",
        "trigger_kind IN ('manual', 'schedule', 'nested', 'rerun', 'webhook')",
    )
