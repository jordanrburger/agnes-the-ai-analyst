"""data_app_files + data_app_deployments + data_apps.size.

Hosted-app file metadata, deployment history, and the Postgres-only nullable
``data_apps.size`` column (``xsmall`` | ``small`` | ``medium`` | ``large``,
NULL = never sized) with a CHECK constraint. No DuckDB ladder step: a
DuckDB-backed row lacks the column and ``src.data_apps.sizes.resolve`` reads
that as the default class.

Revision ID: 0307_data_app_files_deployments
Revises: 0306_artifact_follows_and_events
Create Date: 2026-10-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0307_data_app_files_deployments"
down_revision: str | None = "0306_artifact_follows_and_events"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("data_apps", sa.Column("size", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_data_apps_size",
        "data_apps",
        "size IS NULL OR size IN ('xsmall', 'small', 'medium', 'large')",
    )
    op.create_table(
        "data_app_files",
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("path", sa.String(), nullable=False),
        sa.Column("content_type", sa.String(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(), nullable=False),
        sa.Column("uploaded_by", sa.String(), nullable=False),
        sa.Column("uploaded_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("app_id", "path", name="pk_data_app_files"),
    )
    op.create_table(
        "data_app_deployments",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("sha", sa.String(), nullable=False, server_default=""),
        sa.Column("mode", sa.String(), nullable=False, server_default="prod"),
        sa.Column("ref", sa.String(), nullable=False, server_default=""),
        sa.Column("trigger", sa.String(), nullable=False, server_default="manual"),
        sa.Column("triggered_by", sa.String(), nullable=False, server_default=""),
        sa.Column("started_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("state", sa.String(), nullable=False, server_default="deploying"),
        sa.Column("error", sa.String(), nullable=False, server_default=""),
        sa.Column("deploy_check", JSONB(), nullable=True),
        sa.Column("log_tail", sa.Text(), nullable=False, server_default=""),
        sa.Column("rollback_of", sa.String(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_data_app_deployments"),
    )
    op.create_index(
        "ix_data_app_deployments_app_started",
        "data_app_deployments",
        ["app_id", sa.text("started_at DESC")],
    )


def downgrade() -> None:
    op.drop_constraint("ck_data_apps_size", "data_apps", type_="check")
    op.drop_column("data_apps", "size")
    op.drop_index("ix_data_app_deployments_app_started", table_name="data_app_deployments")
    op.drop_table("data_app_deployments")
    op.drop_table("data_app_files")
