"""metric_owners and metric_approvals: owner assignment and immutable approvals for verified metrics

Revision ID: 0254_metric_approvals
Revises: 0253_drop_memory_mining_consent
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0254_metric_approvals"
down_revision: str | Sequence[str] | None = "0253_drop_memory_mining_consent"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "metric_owners",
        sa.Column("metric_id", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("assigned_by", sa.String(), nullable=True),
        sa.Column(
            "assigned_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("metric_id", name="pk_metric_owners"),
    )
    op.create_index("ix_metric_owners_owner_user_id", "metric_owners", ["owner_user_id"])
    op.create_table(
        "metric_approvals",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("metric_id", sa.String(), nullable=False),
        sa.Column("definition_hash", sa.String(), nullable=False),
        sa.Column("definition", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("contract", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=True),
        sa.Column("approved_by", sa.String(), nullable=False),
        sa.Column(
            "approved_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("admin_override", sa.Boolean(), server_default=sa.text("FALSE"), nullable=False),
        sa.Column("max_age_s", sa.Integer(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.String(), nullable=True),
        sa.Column("revoke_reason", sa.Text(), nullable=True),
        sa.CheckConstraint("max_age_s >= 60", name="ck_metric_approvals_max_age_s"),
        sa.PrimaryKeyConstraint("id", name="pk_metric_approvals"),
    )
    op.create_index("ix_metric_approvals_metric_id_approved_at", "metric_approvals", ["metric_id", "approved_at"])


def downgrade() -> None:
    op.drop_index("ix_metric_approvals_metric_id_approved_at", table_name="metric_approvals")
    op.drop_table("metric_approvals")
    op.drop_index("ix_metric_owners_owner_user_id", table_name="metric_owners")
    op.drop_table("metric_owners")
