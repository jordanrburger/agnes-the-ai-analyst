"""Remove the agnes-ops package and demote the Maintainer group seeded by the retired maintainer_ops switch.

Revision ID: 0620_remove_maintainer_ops
Revises: 0618_directory_person_read_error
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0620_remove_maintainer_ops"
down_revision: str | None = "0619_chat_message_spend_usd"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OPS_PACKAGE_SLUG = "agnes-ops"
PACKAGE_SEED_ACTOR = "system_seed"
MAINTAINER_GROUP = "Maintainer"
GROUP_SEED_ACTOR = "system:seed"


def _remove_ops_package(bind: sa.engine.Connection, tables: set[str]) -> None:
    if not {"data_packages", "data_package_tables"} <= tables:
        return
    package_id = bind.execute(
        sa.text("SELECT id FROM data_packages WHERE slug = :slug AND created_by = :actor"),
        {"slug": OPS_PACKAGE_SLUG, "actor": PACKAGE_SEED_ACTOR},
    ).scalar()
    if package_id is None:
        return
    params = {"id": package_id}
    if "resource_grants" in tables:
        bind.execute(
            sa.text("DELETE FROM resource_grants WHERE resource_type = 'data_package' AND resource_id = :id"), params
        )
    if "user_stack_subscriptions" in tables:
        bind.execute(
            sa.text("DELETE FROM user_stack_subscriptions WHERE resource_type = 'data_package' AND resource_id = :id"),
            params,
        )
    if "data_package_semantic_models" in tables:
        bind.execute(sa.text("DELETE FROM data_package_semantic_models WHERE package_id = :id"), params)
    if "data_package_tools" in tables:
        bind.execute(sa.text("DELETE FROM data_package_tools WHERE package_id = :id"), params)
    bind.execute(sa.text("DELETE FROM data_package_tables WHERE package_id = :id"), params)
    bind.execute(sa.text("DELETE FROM data_packages WHERE id = :id"), params)


def _demote_maintainer_group(bind: sa.engine.Connection, tables: set[str]) -> None:
    if "user_groups" not in tables:
        return
    group_id = bind.execute(
        sa.text("SELECT id FROM user_groups WHERE name = :name AND is_system AND created_by = :actor"),
        {"name": MAINTAINER_GROUP, "actor": GROUP_SEED_ACTOR},
    ).scalar()
    if group_id is None:
        return
    bind.execute(sa.text("UPDATE user_groups SET is_system = FALSE WHERE id = :id"), {"id": group_id})


def upgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names())
    _remove_ops_package(bind, tables)
    _demote_maintainer_group(bind, tables)


def downgrade() -> None:
    pass
