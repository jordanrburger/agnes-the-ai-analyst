"""data_app_ownership_offers

Revision ID: 261204_data_app_ownership_offers
Revises: 261203_chat_model_provider, 261203_wf_task_delivered
Create Date: 2026-12-04
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "261204_data_app_ownership_offers"
down_revision: str | Sequence[str] | None = ("261203_chat_model_provider", "261203_wf_task_delivered")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "data_app_ownership_offers",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("app_id", sa.String(), sa.ForeignKey("data_apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("to_user_id", sa.String(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("message", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("status", sa.String(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("owner_data_access_confirmed", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("keep_as_collaborator", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("close_reason", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.String(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending','accepted','declined','cancelled','closed')",
            name="ck_data_app_ownership_offers_status",
        ),
        sa.CheckConstraint(
            "char_length(message) <= 1000",
            name="ck_data_app_ownership_offers_message_len",
        ),
    )
    op.create_index(
        "uq_data_app_ownership_offers_pending",
        "data_app_ownership_offers",
        ["app_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "idx_data_app_ownership_offers_to",
        "data_app_ownership_offers",
        ["to_user_id", "status", "created_at"],
    )
    op.create_index(
        "idx_data_app_ownership_offers_from",
        "data_app_ownership_offers",
        ["from_user_id", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("idx_data_app_ownership_offers_from", table_name="data_app_ownership_offers")
    op.drop_index("idx_data_app_ownership_offers_to", table_name="data_app_ownership_offers")
    op.drop_index("uq_data_app_ownership_offers_pending", table_name="data_app_ownership_offers")
    op.drop_table("data_app_ownership_offers")
