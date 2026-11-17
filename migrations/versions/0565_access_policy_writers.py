from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0565_access_policy_writers"
down_revision = "0564_connector_shares_people"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "access_policy_writers",
        sa.Column("table_id", sa.String(), sa.ForeignKey("table_registry.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("account_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column(
            "granted_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("clock_timestamp()")
        ),
    )
    op.create_index("ix_access_policy_writers_account_id", "access_policy_writers", ["account_id"])
    op.add_column("data_app_job_runs", sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
    op.execute("UPDATE data_app_job_runs SET created_at = started_at")
    op.alter_column("data_app_job_runs", "created_at", nullable=False, server_default=sa.text("clock_timestamp()"))
    op.add_column("data_app_job_runs", sa.Column("sha", sa.String(), nullable=True))
    op.execute(
        "UPDATE data_app_job_runs r SET sha = d.sha FROM data_app_deployments d "
        "WHERE d.app_id = r.app_id AND d.id = r.deployment_id"
    )


def downgrade() -> None:
    op.drop_column("data_app_job_runs", "sha")
    op.drop_column("data_app_job_runs", "created_at")
    op.drop_table("access_policy_writers")
