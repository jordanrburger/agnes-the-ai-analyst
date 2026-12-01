"""agent_schedule_proposals.tool_names, tool_grants and granted_keys: the tools a schedule's runs call, the approvals they need unattended, and the approvals its confirmation added

Revision ID: 0704_schedule_tool_grants
Revises: 0703_corpus_chunk_embed_model
Create Date: 2026-12-01
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0704_schedule_tool_grants"
down_revision: str | Sequence[str] | None = "0703_corpus_chunk_embed_model"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("agent_schedule_proposals", sa.Column("tool_names", postgresql.JSONB(), nullable=True))
    op.add_column("agent_schedule_proposals", sa.Column("tool_grants", postgresql.JSONB(), nullable=True))
    op.add_column("agent_schedule_proposals", sa.Column("granted_keys", postgresql.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("agent_schedule_proposals", "granted_keys")
    op.drop_column("agent_schedule_proposals", "tool_grants")
    op.drop_column("agent_schedule_proposals", "tool_names")
