"""data app collaborators

Revision ID: 0335_data_app_collaborators
Revises: 0334_data_app_usage
Create Date: 2026-10-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0335_data_app_collaborators"
down_revision: str | None = "0334_data_app_usage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "data_app_collaborators",
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("principal_type", sa.String(), nullable=False),
        sa.Column("principal_id", sa.String(), nullable=False),
        sa.Column("role", sa.String(), nullable=False, server_default="collaborator"),
        sa.Column("granted_by", sa.String(), nullable=False),
        sa.Column("granted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.PrimaryKeyConstraint("app_id", "principal_type", "principal_id", name="pk_data_app_collaborators"),
        sa.CheckConstraint("principal_type IN ('user', 'group')", name="ck_data_app_collaborators_principal_type"),
        sa.CheckConstraint("role IN ('collaborator')", name="ck_data_app_collaborators_role"),
    )
    op.create_index("ix_data_app_collaborators_principal", "data_app_collaborators", ["principal_type", "principal_id"])


def downgrade() -> None:
    op.drop_index("ix_data_app_collaborators_principal", table_name="data_app_collaborators")
    op.drop_table("data_app_collaborators")
