"""session_facet_embeddings: one vector per facet and model

Revision ID: 0667_facet_embeddings_per_model
Revises: 0666_settings_change_withdrawn
Create Date: 2026-11-25
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0667_facet_embeddings_per_model"
down_revision: str | Sequence[str] | None = "0666_settings_change_withdrawn"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("UPDATE session_facet_embeddings SET embedding_model = '' WHERE embedding_model IS NULL")
    op.alter_column("session_facet_embeddings", "embedding_model", existing_type=sa.String(), nullable=False)
    op.drop_constraint("session_facet_embeddings_pkey", "session_facet_embeddings", type_="primary")
    op.create_primary_key(
        "session_facet_embeddings_pkey", "session_facet_embeddings", ["source", "thread_id", "embedding_model"]
    )


def downgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute(
        "DELETE FROM session_facet_embeddings a USING session_facet_embeddings b "
        "WHERE a.source = b.source AND a.thread_id = b.thread_id AND a.ctid < b.ctid"
    )
    op.drop_constraint("session_facet_embeddings_pkey", "session_facet_embeddings", type_="primary")
    op.create_primary_key("session_facet_embeddings_pkey", "session_facet_embeddings", ["source", "thread_id"])
    op.alter_column("session_facet_embeddings", "embedding_model", existing_type=sa.String(), nullable=True)
