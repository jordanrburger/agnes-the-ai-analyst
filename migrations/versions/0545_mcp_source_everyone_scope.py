"""MCP source grants on the Everyone group reach every person

Revision ID: 0545_mcp_source_everyone_scope
Revises: 0544_semantic_dataset_links
Create Date: 2026-11-13
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0545_mcp_source_everyone_scope"
down_revision: str | Sequence[str] | None = "0544_semantic_dataset_links"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

EVERYONE_GROUP_NAME = "Everyone"
SCOPE_EVERYONE = "everyone"
MCP_WRITERS = ("mcp_member_access", "mcp_source_default")


def upgrade() -> None:
    conn = op.get_bind()
    everyone_id = conn.execute(
        sa.text("SELECT id FROM user_groups WHERE name = :n"), {"n": EVERYONE_GROUP_NAME}
    ).scalar()
    if everyone_id is None:
        return
    converted = conn.execute(
        sa.text(
            "UPDATE resource_grants rg SET scope = :s "
            "WHERE rg.resource_type = 'mcp_source' AND rg.group_id = :g AND rg.scope IS NULL "
            "AND NOT EXISTS (SELECT 1 FROM purchased_access pa WHERE pa.mcp_source_id = rg.resource_id)"
        ),
        {"s": SCOPE_EVERYONE, "g": everyone_id},
    ).rowcount
    held_back = conn.execute(
        sa.text(
            "SELECT COUNT(*) FROM resource_grants "
            "WHERE resource_type = 'mcp_source' AND group_id = :g AND scope IS NULL"
        ),
        {"g": everyone_id},
    ).scalar_one()
    if converted:
        logger.info(
            "0545: %d MCP source grant(s) on the %r group now reach every person (scope='everyone').",
            converted,
            EVERYONE_GROUP_NAME,
        )
    if held_back:
        logger.warning(
            "0545: %d MCP source grant(s) on the %r group belong to a Purchased Access and were left as "
            "group grants; the wallet manages who reaches those sources.",
            held_back,
            EVERYONE_GROUP_NAME,
        )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text(
            "UPDATE resource_grants SET scope = NULL "
            "WHERE resource_type = 'mcp_source' AND scope = :s AND source IN :writers "
            "AND group_id = (SELECT id FROM user_groups WHERE name = :n)"
        ).bindparams(sa.bindparam("writers", expanding=True)),
        {"s": SCOPE_EVERYONE, "n": EVERYONE_GROUP_NAME, "writers": list(MCP_WRITERS)},
    )
