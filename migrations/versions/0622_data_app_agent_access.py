from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0622_data_app_agent_access"
down_revision = "0621_semantic_translator_version"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_app_agent_access",
        sa.Column("app_id", sa.String(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("synced_by", sa.String(), nullable=True),
        sa.Column("manifest_sha", sa.String(), nullable=True),
        sa.Column("updated_by", sa.String(), nullable=True),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["app_id"], ["data_apps.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("app_id"),
    )


def downgrade() -> None:
    op.drop_table("data_app_agent_access")
