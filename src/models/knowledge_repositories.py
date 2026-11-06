from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class KnowledgeRepository(Base):
    __tablename__ = "knowledge_repositories"

    user_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
    )
    head_sha: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger, server_default=sa.text("0"), nullable=False)
    last_push_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    indexed_sha: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    local_only_paths: Mapped[Any] = mapped_column(JSONB, server_default=sa.text("'[]'::jsonb"), nullable=False)
    lease_enforced_at: Mapped[datetime | None] = mapped_column(sa.DateTime(timezone=True), nullable=True)
    capture_sha: Mapped[str | None] = mapped_column(sa.String, nullable=True)


class KnowledgeRepositoryFile(Base):
    __tablename__ = "knowledge_repository_files"
    __table_args__ = (
        sa.Index(
            "idx_knowledge_repository_files_shared",
            "user_id",
            postgresql_where=sa.text("federation_scope <> 'none'"),
        ),
    )

    user_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    path: Mapped[str] = mapped_column(sa.String, primary_key=True)
    blob_sha: Mapped[str] = mapped_column(sa.String, nullable=False)
    commit_sha: Mapped[str] = mapped_column(sa.String, nullable=False)
    kind: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    type: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    title: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    visibility: Mapped[str] = mapped_column(sa.String, nullable=False)
    federation_scope: Mapped[str] = mapped_column(sa.String, server_default=sa.text("'none'"), nullable=False)
    label: Mapped[Any] = mapped_column(JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False)
    frontmatter: Mapped[Any] = mapped_column(JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False)
    size_bytes: Mapped[int] = mapped_column(sa.BigInteger, server_default=sa.text("0"), nullable=False)
    captured_blob_sha: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False
    )


class KnowledgeRepositoryChunk(Base):
    __tablename__ = "knowledge_repository_chunks"
    __table_args__ = (
        sa.Index("idx_knowledge_repository_chunks_file", "user_id", "path"),
        sa.Index("idx_knowledge_repository_chunks_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=False), primary_key=True)
    user_id: Mapped[str] = mapped_column(sa.String, nullable=False)
    path: Mapped[str] = mapped_column(sa.String, nullable=False)
    ordinal: Mapped[int] = mapped_column(sa.Integer, nullable=False)
    section_path: Mapped[str | None] = mapped_column(sa.String, nullable=True)
    text: Mapped[str] = mapped_column(sa.Text, nullable=False)
    tsv: Mapped[Any] = mapped_column(TSVECTOR, nullable=False)
    embedding: Mapped[list[float] | None] = mapped_column(sa.ARRAY(sa.REAL), nullable=True)


class KnowledgeRepositoryLink(Base):
    __tablename__ = "knowledge_repository_links"
    __table_args__ = (sa.Index("idx_knowledge_repository_links_to", "user_id", "to_path"),)

    user_id: Mapped[str] = mapped_column(sa.String, primary_key=True)
    from_path: Mapped[str] = mapped_column(sa.String, primary_key=True)
    to_path: Mapped[str] = mapped_column(sa.String, primary_key=True)
    link_text: Mapped[str] = mapped_column(sa.String, primary_key=True)
