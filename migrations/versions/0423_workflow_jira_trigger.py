"""Let a workflow trigger be signed as a Jira webhook.

Revision ID: 0423_workflow_jira_trigger
Revises: 0422_mcp_source_instructions
"""

from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = "0423_workflow_jira_trigger"
down_revision: str | Sequence[str] | None = "0422_mcp_source_instructions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_workflow_triggers_provider", "workflow_triggers", type_="check")
    op.create_check_constraint(
        "ck_workflow_triggers_provider",
        "workflow_triggers",
        "provider IN ('agnes', 'github', 'linear', 'jira')",
    )


def downgrade() -> None:
    op.execute("DELETE FROM workflow_triggers WHERE provider = 'jira'")
    op.drop_constraint("ck_workflow_triggers_provider", "workflow_triggers", type_="check")
    op.create_check_constraint(
        "ck_workflow_triggers_provider",
        "workflow_triggers",
        "provider IN ('agnes', 'github', 'linear')",
    )
