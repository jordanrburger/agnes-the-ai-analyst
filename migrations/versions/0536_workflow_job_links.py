"""workflow_job_links: the job run each app.run_job step started, keyed by the step key.

Revision ID: 0536_workflow_job_links
Revises: 0535_artifact_recent_opens
Create Date: 2026-11-12
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0536_workflow_job_links"
down_revision: str | Sequence[str] | None = "0535_artifact_recent_opens"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workflow_job_links",
        sa.Column("root_run_id", sa.String(), sa.ForeignKey("workflow_runs.id", ondelete="CASCADE"), nullable=False),
        sa.Column("invocation_key", sa.String(), nullable=False),
        sa.Column("job_run_id", sa.String(), nullable=False),
        sa.Column("artifact_id", sa.String(), nullable=False),
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("app_slug", sa.String(), nullable=False),
        sa.Column("job_name", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("settled_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("root_run_id", "invocation_key", name="pk_workflow_job_links"),
        sa.UniqueConstraint("job_run_id", name="uq_workflow_job_links_job_run"),
    )


def downgrade() -> None:
    op.drop_table("workflow_job_links")
