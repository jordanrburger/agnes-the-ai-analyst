"""knowledge_repository_files/chunks/links: the owner-only search index of each Personal Knowledge Repository, and chat_sessions.knowledge_repository_touched_at

Revision ID: 0375_knowledge_repository_index
Revises: 0374_knowledge_repository_leases
Create Date: 2026-10-21
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR

revision: str = "0375_knowledge_repository_index"
down_revision: str | Sequence[str] | None = "0374_knowledge_repository_leases"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    existing = set(sa.inspect(op.get_bind()).get_table_names())
    if "knowledge_repository_files" not in existing:
        op.create_table(
            "knowledge_repository_files",
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("path", sa.String(), nullable=False),
            sa.Column("blob_sha", sa.String(), nullable=False),
            sa.Column("commit_sha", sa.String(), nullable=False),
            sa.Column("kind", sa.String(), nullable=True),
            sa.Column("type", sa.String(), nullable=True),
            sa.Column("title", sa.String(), nullable=True),
            sa.Column("visibility", sa.String(), nullable=False),
            sa.Column("federation_scope", sa.String(), server_default=sa.text("'none'"), nullable=False),
            sa.Column("label", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
            sa.Column("frontmatter", JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False),
            sa.Column("size_bytes", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
            sa.Column(
                "updated_at", sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
            ),
            sa.PrimaryKeyConstraint("user_id", "path", name="pk_knowledge_repository_files"),
        )
    if "knowledge_repository_chunks" not in existing:
        op.create_table(
            "knowledge_repository_chunks",
            sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("path", sa.String(), nullable=False),
            sa.Column("ordinal", sa.Integer(), nullable=False),
            sa.Column("section_path", sa.String(), nullable=True),
            sa.Column("text", sa.Text(), nullable=False),
            sa.Column("tsv", TSVECTOR(), nullable=False),
            sa.Column("embedding", sa.ARRAY(sa.REAL()), nullable=True),
            sa.PrimaryKeyConstraint("id", name="pk_knowledge_repository_chunks"),
        )
        op.create_index("idx_knowledge_repository_chunks_file", "knowledge_repository_chunks", ["user_id", "path"])
        op.create_index(
            "idx_knowledge_repository_chunks_tsv",
            "knowledge_repository_chunks",
            ["tsv"],
            postgresql_using="gin",
        )
    if "knowledge_repository_links" not in existing:
        op.create_table(
            "knowledge_repository_links",
            sa.Column("user_id", sa.String(), nullable=False),
            sa.Column("from_path", sa.String(), nullable=False),
            sa.Column("to_path", sa.String(), nullable=False),
            sa.Column("link_text", sa.String(), nullable=False),
            sa.PrimaryKeyConstraint(
                "user_id", "from_path", "to_path", "link_text", name="pk_knowledge_repository_links"
            ),
        )
        op.create_index("idx_knowledge_repository_links_to", "knowledge_repository_links", ["user_id", "to_path"])
    columns = {c["name"] for c in sa.inspect(op.get_bind()).get_columns("chat_sessions")}
    if "knowledge_repository_touched_at" not in columns:
        op.add_column(
            "chat_sessions", sa.Column("knowledge_repository_touched_at", sa.DateTime(timezone=True), nullable=True)
        )


def downgrade() -> None:
    op.drop_column("chat_sessions", "knowledge_repository_touched_at")
    op.drop_table("knowledge_repository_links")
    op.drop_table("knowledge_repository_chunks")
    op.drop_table("knowledge_repository_files")
