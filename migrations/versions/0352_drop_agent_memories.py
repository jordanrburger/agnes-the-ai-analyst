"""drop agent_memories: every note now lives in memory_items

Revision ID: 0352_drop_agent_memories
Revises: 0351_memory_notes
Create Date: 2026-10-18
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0352_drop_agent_memories"
down_revision: str | Sequence[str] | None = "0351_memory_notes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("agent_memories")


def downgrade() -> None:
    op.create_table(
        "agent_memories",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("owner_user_id", sa.String(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("source_session_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=True),
        sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_turn_id", sa.String(), nullable=True),
        sa.Column("source_message_id", sa.String(), nullable=True),
        sa.Column("origin", sa.String(), nullable=True),
        sa.Column("reason", sa.String(), nullable=True),
        sa.Column("replaces_id", sa.String(), nullable=True),
        sa.Column("written_by_user_id", sa.String(), nullable=True),
        sa.Column("shared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("client", sa.String(), nullable=True),
        sa.Column("client_session_id", sa.String(), nullable=True),
    )
    op.execute(
        """
        INSERT INTO agent_memories (id, agent_id, owner_user_id, content, source_session_id, status, created_at,
                                    activated_at, archived_at, source_turn_id, source_message_id, origin, reason,
                                    replaces_id, written_by_user_id, shared_at, client, client_session_id)
        SELECT i.id,
               COALESCE(i.scope_agent_id,
                        (SELECT a.id FROM agents a WHERE a.owner_user_id = i.scope_user_id AND a.is_default
                         ORDER BY a.deleted_at IS NULL DESC, a.created_at LIMIT 1)),
               COALESCE((SELECT a.owner_user_id FROM agents a WHERE a.id = i.scope_agent_id), i.scope_user_id),
               r.statement, f.source_session_id,
               CASE i.status WHEN 'retired' THEN 'archived' ELSE i.status END,
               i.created_at, i.activated_at, i.retired_at, f.source_turn_id, f.source_message_id, r.origin, r.reason,
               i.replaces_item_id, f.created_by, i.shared_at, r.client, r.client_session_id
        FROM memory_items i
        JOIN memory_item_revisions r ON r.item_id = i.id AND r.revision = i.current_revision
        JOIN memory_item_revisions f ON f.item_id = i.id AND f.revision = 1
        WHERE i.provenance = 'note' AND i.scope_kind IN ('user', 'agent', 'agent_user')
          AND COALESCE(i.scope_agent_id,
                       (SELECT a.id FROM agents a WHERE a.owner_user_id = i.scope_user_id AND a.is_default LIMIT 1))
              IS NOT NULL
        """
    )
