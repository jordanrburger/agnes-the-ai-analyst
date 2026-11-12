"""knowledge_repositories: one hosted Personal Knowledge Repository per person, owner-only

Revision ID: 0370_knowledge_repositories
Revises: 0369_telemetry_batch_session_ids
Create Date: 2026-10-20
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0370_knowledge_repositories"
down_revision: str | Sequence[str] | None = "0369_telemetry_batch_session_ids"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    if "knowledge_repositories" in set(sa.inspect(op.get_bind()).get_table_names()):
        return
    op.create_table(
        "knowledge_repositories",
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
        ),
        sa.Column("head_sha", sa.String(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("last_push_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("indexed_sha", sa.String(), nullable=True),
        sa.Column("local_only_paths", JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column("lease_enforced_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("user_id", name="pk_knowledge_repositories"),
    )


def downgrade() -> None:
    op.drop_table("knowledge_repositories")
