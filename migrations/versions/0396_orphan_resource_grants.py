from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0396_orphan_resource_grants"
down_revision: str | Sequence[str] | None = "0395_assist_followup"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNERS = (
    ("mcp_source", "mcp_sources"),
    ("semantic_model", "semantic_models"),
    ("design_system", "design_systems"),
    ("artifact", "artifacts"),
)


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names())
    if "resource_grants" not in tables:
        return
    for resource_type, owner in OWNERS:
        if owner not in tables:
            continue
        match = "CAST(o.id AS TEXT) = g.resource_id"
        if "slug" in {c["name"] for c in inspector.get_columns(owner)}:
            match += " OR o.slug = g.resource_id"
        bind.execute(
            sa.text(
                "DELETE FROM resource_grants g WHERE g.resource_type = :rtype "
                f"AND NOT EXISTS (SELECT 1 FROM {owner} o WHERE {match})"
            ),
            {"rtype": resource_type},
        )


def downgrade() -> None:
    pass
