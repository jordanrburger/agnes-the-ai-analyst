"""memory scope: revisions carry a scope, groups by id, items index their current scope

Revision ID: 0350_memory_scope
Revises: 0349_chat_channel_read_marks
Create Date: 2026-10-16
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0350_memory_scope"
down_revision: str | Sequence[str] | None = "0349_chat_channel_read_marks"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

GROUP_SCOPE = r"^group:[^\s:/]{1,128}$"


def upgrade() -> None:
    op.alter_column("memory_item_revisions", "audience", new_column_name="scope")
    op.add_column("memory_items", sa.Column("scope_kind", sa.String(), nullable=False, server_default="all"))
    op.add_column("memory_items", sa.Column("scope_group_id", sa.String(), nullable=True))
    op.add_column("memory_items", sa.Column("scope_user_id", sa.String(), nullable=True))
    op.add_column("memory_items", sa.Column("scope_agent_id", sa.String(), nullable=True))
    op.execute(
        """
        UPDATE memory_item_revisions r
        SET scope = 'group:' || g.id
        FROM user_groups g
        WHERE r.scope = 'group:' || g.name
          AND NOT EXISTS (SELECT 1 FROM user_groups x WHERE 'group:' || x.id = r.scope)
        """
    )
    op.execute(
        """
        UPDATE improvement_proposals p
        SET payload = (p.payload - 'audience') || jsonb_build_object(
            'scope',
            COALESCE(
                p.payload->>'scope',
                (SELECT 'group:' || g.id FROM user_groups g
                 WHERE p.payload->>'audience' = 'group:' || g.name
                   AND NOT EXISTS (SELECT 1 FROM user_groups x WHERE 'group:' || x.id = p.payload->>'audience')
                 LIMIT 1),
                p.payload->>'audience',
                'all'
            )
        )
        WHERE p.payload ? 'audience'
        """
    )
    op.execute(
        "UPDATE improvement_proposals SET payload = payload || jsonb_build_object('scope', 'all') "
        "WHERE NOT payload ? 'scope'"
    )
    op.execute(
        sa.text(
            """
            UPDATE memory_items i
            SET scope_kind = CASE WHEN r.scope ~ :group THEN 'group'
                                  WHEN r.scope = 'all' THEN 'all' ELSE 'invalid' END,
                scope_group_id = CASE WHEN r.scope ~ :group THEN substr(r.scope, 7) END
            FROM memory_item_revisions r
            WHERE r.item_id = i.id AND r.revision = i.current_revision
            """
        ).bindparams(group=GROUP_SCOPE)
    )
    op.create_index("idx_memory_items_scope", "memory_items", ["scope_kind", "scope_group_id"])
    op.create_index(
        "idx_memory_items_scope_owner",
        "memory_items",
        ["scope_user_id", "scope_agent_id"],
        postgresql_where=sa.text("scope_kind <> 'all' AND scope_kind <> 'group'"),
    )


def downgrade() -> None:
    op.execute(
        "UPDATE memory_item_revisions r SET scope = 'group:' || g.name FROM user_groups g WHERE r.scope = 'group:' || g.id"
    )
    op.execute(
        "UPDATE improvement_proposals p SET payload = jsonb_set(p.payload, '{scope}', to_jsonb('group:' || g.name)) "
        "FROM user_groups g WHERE p.payload->>'scope' = 'group:' || g.id"
    )
    op.drop_index("idx_memory_items_scope_owner", table_name="memory_items")
    op.drop_index("idx_memory_items_scope", table_name="memory_items")
    for column in ("scope_agent_id", "scope_user_id", "scope_group_id", "scope_kind"):
        op.drop_column("memory_items", column)
    op.execute(
        "UPDATE improvement_proposals SET payload = (payload - 'scope') || jsonb_build_object('audience', payload->>'scope') "
        "WHERE payload ? 'scope'"
    )
    op.alter_column("memory_item_revisions", "scope", new_column_name="audience")
