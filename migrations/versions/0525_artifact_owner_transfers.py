"""artifact_ownership_transfers: an owner's offer to hand an artifact to another person, pending until they accept.

Revision ID: 0525_artifact_owner_transfers
Revises: 0524_sync_state_disk_wait
Create Date: 2026-11-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0525_artifact_owner_transfers"
down_revision: str | Sequence[str] | None = "0524_sync_state_disk_wait"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "artifact_ownership_transfers",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("artifact_id", sa.String(), sa.ForeignKey("artifacts.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("to_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("message", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("close_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending','accepted','declined','cancelled','superseded')",
            name="ck_artifact_ownership_transfers_status",
        ),
        sa.CheckConstraint(
            "char_length(message) <= 1000",
            name="ck_artifact_ownership_transfers_message_len",
        ),
    )
    op.create_index(
        "uq_artifact_ownership_transfers_pending",
        "artifact_ownership_transfers",
        ["artifact_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "idx_artifact_ownership_transfers_to",
        "artifact_ownership_transfers",
        ["to_user_id", "status", "created_at"],
    )
    op.create_index(
        "idx_artifact_ownership_transfers_from",
        "artifact_ownership_transfers",
        ["from_user_id", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_artifact_ownership_transfers_from", table_name="artifact_ownership_transfers")
    op.drop_index("idx_artifact_ownership_transfers_to", table_name="artifact_ownership_transfers")
    op.drop_index("uq_artifact_ownership_transfers_pending", table_name="artifact_ownership_transfers")
    op.drop_table("artifact_ownership_transfers")
