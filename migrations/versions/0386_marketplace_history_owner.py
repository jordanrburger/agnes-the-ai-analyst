from __future__ import annotations

from alembic import op

revision = "0386_marketplace_history_owner"
down_revision = "0385_marketplace_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        "DELETE FROM marketplace_plugin_version_events e WHERE NOT EXISTS "
        "(SELECT 1 FROM marketplace_registry r WHERE r.id = e.marketplace_id) "
        "OR NOT EXISTS (SELECT 1 FROM marketplace_plugin_history h "
        "WHERE h.marketplace_id = e.marketplace_id AND h.name = e.name)"
    )
    op.execute(
        "DELETE FROM marketplace_plugin_history h WHERE NOT EXISTS "
        "(SELECT 1 FROM marketplace_registry r WHERE r.id = h.marketplace_id)"
    )
    op.create_foreign_key(
        "fk_marketplace_history_registry",
        "marketplace_plugin_history",
        "marketplace_registry",
        ["marketplace_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.create_foreign_key(
        "fk_marketplace_version_history",
        "marketplace_plugin_version_events",
        "marketplace_plugin_history",
        ["marketplace_id", "name"],
        ["marketplace_id", "name"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    op.drop_constraint("fk_marketplace_version_history", "marketplace_plugin_version_events", type_="foreignkey")
    op.drop_constraint("fk_marketplace_history_registry", "marketplace_plugin_history", type_="foreignkey")
