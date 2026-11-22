from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0632_nav_pins"
down_revision = "0631_data_app_agent_access"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "nav_pins",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("app_slug", sa.String(), nullable=False),
        sa.Column("tab_id", sa.String(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("kind IN ('app', 'app_tab')", name="ck_nav_pins_kind"),
        sa.CheckConstraint(
            "(kind = 'app' AND tab_id IS NULL) OR (kind = 'app_tab' AND tab_id IS NOT NULL)",
            name="ck_nav_pins_tab_matches_kind",
        ),
    )
    op.create_index("ix_nav_pins_user_id", "nav_pins", ["user_id"])
    op.create_index(
        "uq_nav_pins_user_target",
        "nav_pins",
        ["user_id", "kind", "app_slug", sa.text("coalesce(tab_id, '')")],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_nav_pins_user_target", table_name="nav_pins")
    op.drop_index("ix_nav_pins_user_id", table_name="nav_pins")
    op.drop_table("nav_pins")
