"""data app deployment notes

A free-text note the owner or an admin attaches to a deployment history row.

Revision ID: 0333_data_app_deployment_notes
Revises: 0332_data_app_deploy_approval
Create Date: 2026-10-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0333_data_app_deployment_notes"
down_revision: str | None = "0332_data_app_deploy_approval"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "data_app_deployments",
        sa.Column("note", sa.Text(), nullable=False, server_default=""),
    )


def downgrade() -> None:
    op.drop_column("data_app_deployments", "note")
