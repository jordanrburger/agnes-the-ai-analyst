"""A workflow activation can be a test snapshot of a saved version

Revision ID: 0575_workflow_test_snapshots
Revises: 0574_resolve_stale_review_holds
Create Date: 2026-11-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0575_workflow_test_snapshots"
down_revision: str | Sequence[str] | None = "0574_resolve_stale_review_holds"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_constraint("ck_workflow_activations_state", "workflow_activations", type_="check")
    op.drop_constraint("ck_workflow_activations_retired", "workflow_activations", type_="check")
    op.create_check_constraint(
        "ck_workflow_activations_state",
        "workflow_activations",
        "state IN ('active', 'superseded', 'retired', 'test')",
    )
    op.create_check_constraint(
        "ck_workflow_activations_retired",
        "workflow_activations",
        "(state IN ('active', 'test')) = (retired_at IS NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("ck_workflow_activations_state", "workflow_activations", type_="check")
    op.drop_constraint("ck_workflow_activations_retired", "workflow_activations", type_="check")
    op.execute(
        sa.text("UPDATE workflow_activations SET state = 'retired', retired_at = activated_at WHERE state = 'test'")
    )
    op.create_check_constraint(
        "ck_workflow_activations_state",
        "workflow_activations",
        "state IN ('active', 'superseded', 'retired')",
    )
    op.create_check_constraint(
        "ck_workflow_activations_retired",
        "workflow_activations",
        "(state = 'active') = (retired_at IS NULL)",
    )
