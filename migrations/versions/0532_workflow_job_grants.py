"""workflow_job_grants: the one service app job an instance workflow may start.

Revision ID: 0532_workflow_job_grants
Revises: 0531_workflow_run_error_code
Create Date: 2026-11-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0532_workflow_job_grants"
down_revision: str | Sequence[str] | None = "0531_workflow_run_error_code"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workflow_job_grants",
        sa.Column(
            "workflow_artifact_id",
            sa.String(),
            sa.ForeignKey("workflows.artifact_id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("app_id", sa.String(), sa.ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("job_name", sa.String(), nullable=False),
        sa.Column("service_account_id", sa.String(), nullable=False),
        sa.Column("granted_by", sa.String(), nullable=False),
        sa.Column(
            "granted_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
    )


def downgrade() -> None:
    op.drop_table("workflow_job_grants")
