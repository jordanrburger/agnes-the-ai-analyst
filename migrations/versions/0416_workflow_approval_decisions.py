"""workflow approvals: keep the rejection reason, a typed decision code and the escalation link

Revision ID: 0416_workflow_approval_decisions
Revises: 0415_artifact_working_copy_chat
Create Date: 2026-10-27
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0416_workflow_approval_decisions"
down_revision: str | Sequence[str] | None = "0415_artifact_working_copy_chat"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_STATES_NEW = "'pending', 'approved', 'denied', 'expired', 'cancelled', 'consumed', 'escalated'"
_STATES_OLD = "'pending', 'approved', 'denied', 'expired', 'cancelled', 'consumed'"


def upgrade() -> None:
    op.add_column("workflow_approvals", sa.Column("decision_reason", sa.Text(), nullable=True))
    op.add_column("workflow_approvals", sa.Column("decision_code", sa.String(), nullable=True))
    op.add_column("workflow_approvals", sa.Column("escalated_from", sa.String(), nullable=True))
    op.drop_constraint("ck_workflow_approvals_state", "workflow_approvals", type_="check")
    op.create_check_constraint("ck_workflow_approvals_state", "workflow_approvals", f"state IN ({_STATES_NEW})")
    op.create_index(
        "uq_workflow_approvals_escalated_from",
        "workflow_approvals",
        ["escalated_from"],
        unique=True,
        postgresql_where=sa.text("escalated_from IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_workflow_approvals_escalated_from", table_name="workflow_approvals")
    op.execute("UPDATE workflow_approvals SET state = 'cancelled' WHERE state = 'escalated'")
    op.drop_constraint("ck_workflow_approvals_state", "workflow_approvals", type_="check")
    op.create_check_constraint("ck_workflow_approvals_state", "workflow_approvals", f"state IN ({_STATES_OLD})")
    op.drop_column("workflow_approvals", "escalated_from")
    op.drop_column("workflow_approvals", "decision_code")
    op.drop_column("workflow_approvals", "decision_reason")
