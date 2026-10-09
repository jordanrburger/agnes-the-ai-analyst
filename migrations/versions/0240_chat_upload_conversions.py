"""chat_upload_conversions: state of the Office-to-PDF fallback for a chat upload

Revision ID: 0240_chat_upload_conversions
Revises: 0239_wallet_scan_failure_detail
Create Date: 2026-10-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0240_chat_upload_conversions"
down_revision: str | None = "0239_wallet_scan_failure_detail"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "chat_upload_conversions",
        sa.Column("upload_id", sa.String(), nullable=False),
        sa.Column("owner_email", sa.String(), nullable=False),
        sa.Column("chat_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("error_class", sa.String(), nullable=True),
        sa.Column("derived_name", sa.String(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.PrimaryKeyConstraint("upload_id", name="pk_chat_upload_conversions"),
    )
    op.create_index("ix_chat_upload_conversions_owner_status", "chat_upload_conversions", ["owner_email", "status"])


def downgrade() -> None:
    op.drop_index("ix_chat_upload_conversions_owner_status", table_name="chat_upload_conversions")
    op.drop_table("chat_upload_conversions")
