"""Workflow approvals and tasks remember the Idempotency-Key of the person's decision.

Revision ID: 0627_decision_idempotency
Revises: 0626_data_app_job_params
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0627_decision_idempotency"
down_revision: str | None = "0626_data_app_job_params"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("workflow_approvals", "workflow_human_tasks")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(table, sa.Column("idempotency_key", sa.String(), nullable=True))
        op.add_column(table, sa.Column("idempotency_fingerprint", sa.String(), nullable=True))


def downgrade() -> None:
    for table in _TABLES:
        op.drop_column(table, "idempotency_fingerprint")
        op.drop_column(table, "idempotency_key")
