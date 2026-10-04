"""Chat user memory: a conversation's "without memory" flag and three note attributes.

``chat_sessions.memory_off`` marks a conversation started without the user's
notes. ``agent_memories.origin`` (``stated`` / ``observed``), ``reason`` (why
an observed note was proposed) and ``replaces_id`` (the active note a new one
supersedes on approval) describe a proposed note.

PG-only under the A3 ratchet: no ``src/db.py`` step. The frozen DuckDB
repositories accept the new arguments and drop them.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0191_chat_user_memory"
down_revision: str | None = "0190_artifact_content_systems"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "chat_sessions",
        sa.Column("memory_off", sa.Boolean(), server_default=sa.text("false"), nullable=True),
    )
    op.add_column("agent_memories", sa.Column("origin", sa.String(), nullable=True))
    op.add_column("agent_memories", sa.Column("reason", sa.String(), nullable=True))
    op.add_column("agent_memories", sa.Column("replaces_id", sa.String(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_memories", "replaces_id")
    op.drop_column("agent_memories", "reason")
    op.drop_column("agent_memories", "origin")
    op.drop_column("chat_sessions", "memory_off")
