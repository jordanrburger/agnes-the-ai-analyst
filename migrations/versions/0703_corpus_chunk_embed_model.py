"""corpus_chunks.embedding_model and corpus_chunk_reuse: which model made a vector, and the vectors kept across a content replace

Revision ID: 0703_corpus_chunk_embed_model
Revises: 0702_chunks_missing_embed_index
Create Date: 2026-11-30
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0703_corpus_chunk_embed_model"
down_revision: str | Sequence[str] | None = "0702_chunks_missing_embed_index"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column("corpus_chunks", sa.Column("embedding_model", sa.String(), nullable=True))
    op.create_table(
        "corpus_chunk_reuse",
        sa.Column("file_id", sa.String(), nullable=False),
        sa.Column("text_sha256", sa.String(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("embedding", postgresql.ARRAY(sa.REAL()), nullable=False),
        sa.ForeignKeyConstraint(["file_id"], ["corpus_files.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("file_id", "text_sha256", "model"),
    )


def downgrade() -> None:
    op.drop_table("corpus_chunk_reuse")
    op.drop_column("corpus_chunks", "embedding_model")
