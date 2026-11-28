from __future__ import annotations

from datetime import datetime
from typing import Any

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SearchDocument(Base):
    __tablename__ = "search_documents"
    __table_args__ = (
        sa.UniqueConstraint("kind", "source_id", name="uq_search_documents_kind_source"),
        sa.Index("ix_search_documents_owner", "kind", "owner_ref"),
        sa.Index("ix_search_documents_tsv", "tsv", postgresql_using="gin"),
    )

    id: Mapped[int] = mapped_column(sa.BigInteger, sa.Identity(always=False), primary_key=True)
    kind: Mapped[str] = mapped_column(sa.String, nullable=False)
    source_id: Mapped[str] = mapped_column(sa.String, nullable=False)
    owner_ref: Mapped[str] = mapped_column(sa.String, nullable=False, server_default=sa.text("''"))
    content: Mapped[str] = mapped_column(sa.Text, nullable=False)
    doc_metadata: Mapped[Any] = mapped_column("metadata", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb"))
    content_hash: Mapped[str] = mapped_column(sa.String, nullable=False)
    tsv: Mapped[Any] = mapped_column(TSVECTOR, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
    )
    updated_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
    )


class SearchVector(Base):
    __tablename__ = "search_vectors"

    doc_id: Mapped[int] = mapped_column(
        sa.BigInteger, sa.ForeignKey("search_documents.id", ondelete="CASCADE"), primary_key=True
    )
    model: Mapped[str] = mapped_column(sa.String, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(sa.ARRAY(sa.REAL), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        sa.DateTime(timezone=True), nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")
    )
