"""data_app_jobs: the jobs an App's deployed agnes-config/jobs.json declares, the runs of each, and the job
rights of a service account.

Revision ID: 0523_data_app_jobs
Revises: 0522_data_app_owner_alerts
Create Date: 2026-11-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0523_data_app_jobs"
down_revision: str | Sequence[str] | None = "0522_data_app_owner_alerts"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("job_scopes", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
    )
    op.create_table(
        "data_app_jobs",
        sa.Column("app_id", sa.String(), sa.ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("schedule", sa.String(), nullable=False),
        sa.Column("timeout_s", sa.Integer(), nullable=False),
        sa.Column("position", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("deployment_id", sa.String(), nullable=True),
        sa.Column("sha", sa.String(), server_default=sa.text("''"), nullable=False),
        sa.Column("defined_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("app_id", "name", name="pk_data_app_jobs"),
    )
    op.create_table(
        "data_app_job_runs",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("app_id", sa.String(), sa.ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("app_slug", sa.String(), nullable=False),
        sa.Column("job_name", sa.String(), nullable=False),
        sa.Column("deployment_id", sa.String(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(), server_default=sa.text("'running'"), nullable=False),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("summary", sa.String(), server_default=sa.text("''"), nullable=False),
        sa.Column("log_tail", sa.Text(), server_default=sa.text("''"), nullable=False),
        sa.Column("triggered_by", sa.String(), nullable=False),
        sa.Column("container_name", sa.String(), nullable=False),
        sa.Column("timeout_s", sa.Integer(), nullable=False),
        sa.Column("credential_ids", JSONB(), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_data_app_job_runs"),
        sa.CheckConstraint(
            "status IN ('running', 'succeeded', 'failed', 'timed_out', 'lost')", name="ck_data_app_job_runs_status"
        ),
    )
    op.create_index(
        "ix_data_app_job_runs_app_job_started",
        "data_app_job_runs",
        ["app_id", "job_name", sa.text("started_at DESC")],
    )
    op.create_index(
        "uq_data_app_job_runs_one_running",
        "data_app_job_runs",
        ["app_id", "job_name"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )


def downgrade() -> None:
    op.drop_index("uq_data_app_job_runs_one_running", table_name="data_app_job_runs")
    op.drop_index("ix_data_app_job_runs_app_job_started", table_name="data_app_job_runs")
    op.drop_table("data_app_job_runs")
    op.drop_table("data_app_jobs")
    op.drop_column("users", "job_scopes")
