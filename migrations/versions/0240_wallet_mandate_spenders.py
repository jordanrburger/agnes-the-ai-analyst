"""Wallet: allowed spenders on a standing Spending Mandate

Revision ID: 0240_wallet_mandate_spenders
Revises: 0239_wallet_scan_failure_detail
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0240_wallet_mandate_spenders"
down_revision: str | Sequence[str] | None = "0239_wallet_scan_failure_detail"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "spending_mandate_spenders",
        sa.Column("mandate_id", sa.String(), nullable=False),
        sa.Column("principal_type", sa.String(), nullable=False),
        sa.Column("principal_id", sa.String(), nullable=False),
        sa.Column("added_by", sa.String(), nullable=False),
        sa.Column("added_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.PrimaryKeyConstraint("mandate_id", "principal_type", "principal_id"),
        sa.ForeignKeyConstraint(
            ["mandate_id"], ["spending_mandates.id"], name="fk_mandate_spenders_mandate", ondelete="CASCADE"
        ),
        sa.CheckConstraint("principal_type IN ('user', 'group')", name="ck_mandate_spenders_type"),
    )
    op.create_index(
        "ix_mandate_spenders_principal", "spending_mandate_spenders", ["principal_type", "principal_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_mandate_spenders_principal", table_name="spending_mandate_spenders")
    op.drop_table("spending_mandate_spenders")
