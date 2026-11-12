"""Agent scope: rewrite builder listing ids on ``plugin`` rows to canonical ids.

Revision ID: 0222_agent_scope_plugin_ids
Revises: 0221_agent_run_dispatch_identity
Create Date: 2026-10-07
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0222_agent_scope_plugin_ids"
down_revision: str | Sequence[str] | None = "0221_agent_run_dispatch_identity"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_STORE_CANONICAL = "substr(s.item_id, 6)"
_STORE_ALIAS = f"""
    s.item_type = 'plugin'
    AND s.item_id LIKE 'flea-%'
    AND strpos(s.item_id, '/') = 0
    AND length(s.item_id) > 5
    AND EXISTS (SELECT 1 FROM store_entities e WHERE e.id = {_STORE_CANONICAL})
"""

_CURATED_CANONICAL = "substr(s.item_id, 9)"
_CURATED_ALIAS = """
    s.item_type = 'plugin'
    AND s.item_id LIKE 'curated-%/%'
    AND length(split_part(s.item_id, '/', 1)) > 8
    AND length(s.item_id) > length(split_part(s.item_id, '/', 1)) + 1
    AND NOT EXISTS (SELECT 1 FROM marketplace_registry m WHERE m.id = split_part(s.item_id, '/', 1))
    AND EXISTS (SELECT 1 FROM marketplace_registry m WHERE m.id = substr(split_part(s.item_id, '/', 1), 9))
"""


def _third_party_admin(row: str) -> str:
    return f"""
        {row}.granted_by IS NOT NULL
        AND {row}.granted_by <> a.owner_user_id
        AND EXISTS (
            SELECT 1 FROM user_group_members m JOIN user_groups g ON g.id = m.group_id
            WHERE g.name = 'Admin' AND m.user_id = {row}.granted_by
        )
    """


def _canonicalize(alias: str, canonical: str) -> None:
    op.execute(
        sa.text(
            f"""
            UPDATE agent_scope c SET granted_by = s.granted_by
            FROM agent_scope s JOIN agents a ON a.id = s.agent_id
            WHERE {alias}
              AND c.agent_id = s.agent_id AND c.item_type = 'plugin' AND c.item_id = {canonical}
              AND {_third_party_admin("s")}
              AND NOT ({_third_party_admin("c")})
            """
        )
    )
    op.execute(
        sa.text(
            f"""
            DELETE FROM agent_scope s
            WHERE {alias}
              AND EXISTS (
                SELECT 1 FROM agent_scope d
                WHERE d.agent_id = s.agent_id AND d.item_type = 'plugin' AND d.item_id = {canonical}
              )
            """
        )
    )
    op.execute(sa.text(f"UPDATE agent_scope s SET item_id = {canonical} WHERE {alias}"))


def upgrade() -> None:
    _canonicalize(_STORE_ALIAS, _STORE_CANONICAL)
    _canonicalize(_CURATED_ALIAS, _CURATED_CANONICAL)


def downgrade() -> None:
    pass
