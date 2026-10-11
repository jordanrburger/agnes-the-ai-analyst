"""agent memory provenance: who wrote each note and whether its owner shared it

Revision ID: 0269_agent_memory_provenance
Revises: 0268_marketplace_token_expiry
Create Date: 2026-10-11
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0269_agent_memory_provenance"
down_revision: str | Sequence[str] | None = "0268_marketplace_token_expiry"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_memories", sa.Column("written_by_user_id", sa.String(), nullable=True))
    op.add_column("agent_memories", sa.Column("shared_at", sa.DateTime(timezone=True), nullable=True))
    op.execute(
        """
        UPDATE agent_memories AS m
        SET written_by_user_id = u.id
        FROM chat_sessions AS s
        JOIN users AS u ON u.email = s.user_email
        WHERE s.id = m.source_session_id AND m.written_by_user_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE agent_memories AS m
        SET written_by_user_id = only_match.id
        FROM chat_sessions AS s
        JOIN LATERAL (
            SELECT min(u.id) AS id
            FROM users AS u
            WHERE lower(u.email) = lower(s.user_email)
            HAVING count(*) = 1
        ) AS only_match ON TRUE
        WHERE s.id = m.source_session_id AND m.written_by_user_id IS NULL
        """
    )
    op.execute(
        """
        UPDATE agent_memories
        SET written_by_user_id = owner_user_id
        WHERE written_by_user_id IS NULL AND source_session_id IS NULL
        """
    )


def downgrade() -> None:
    op.drop_column("agent_memories", "shared_at")
    op.drop_column("agent_memories", "written_by_user_id")
