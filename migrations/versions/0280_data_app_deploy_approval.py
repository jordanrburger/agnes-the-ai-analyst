"""data app deployment approval state

Every deployment history row starts ``draft``; the owner or an admin
explicitly promotes a succeeded one to ``final``. Rollback only offers
``final`` rows as targets.

Revision ID: 0280_data_app_deploy_approval
Revises: 0279_data_app_files_deployments
Create Date: 2026-10-13
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0280_data_app_deploy_approval"
down_revision: str | None = "0279_data_app_files_deployments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "data_app_deployments",
        sa.Column("approval_state", sa.String(), nullable=False, server_default="draft"),
    )
    op.create_check_constraint(
        "ck_data_app_deployments_approval_state",
        "data_app_deployments",
        "approval_state IN ('draft', 'final')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_data_app_deployments_approval_state", "data_app_deployments", type_="check")
    op.drop_column("data_app_deployments", "approval_state")
