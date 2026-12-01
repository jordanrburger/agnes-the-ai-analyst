from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0703_drop_data_app_signals"
down_revision = "0702_chunks_missing_embed_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DELETE FROM notifications WHERE kind = 'data_app_signal'")
    op.drop_table("data_app_signal_reports")
    op.drop_index("ix_data_app_signal_follows_app", table_name="data_app_signal_follows")
    op.drop_table("data_app_signal_follows")
    op.drop_index("ix_data_app_signals_app_open", table_name="data_app_signals")
    op.drop_table("data_app_signals")


def downgrade() -> None:
    op.create_table(
        "data_app_signals",
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("signal_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("severity", sa.String(), server_default="warning", nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("body", sa.String(), nullable=True),
        sa.Column("tab_id", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("app_id", "signal_id"),
        sa.CheckConstraint("severity IN ('info', 'warning', 'critical')", name="ck_data_app_signals_severity"),
    )
    op.create_index("ix_data_app_signals_app_open", "data_app_signals", ["app_id", "resolved_at"])
    op.create_table(
        "data_app_signal_follows",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("kinds", sa.dialects.postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "app_id"),
    )
    op.create_index("ix_data_app_signal_follows_app", "data_app_signal_follows", ["app_id"])
    op.create_table(
        "data_app_signal_reports",
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("reported_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("via", sa.String(), server_default="publish", nullable=False),
        sa.PrimaryKeyConstraint("app_id"),
    )
