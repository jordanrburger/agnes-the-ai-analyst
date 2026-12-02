from __future__ import annotations

from datetime import datetime

from sqlalchemy import REAL, BigInteger, Boolean, DateTime, ForeignKey, String, text
from sqlalchemy.dialects.postgresql import ARRAY as PG_ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class EmbeddingServing(Base):
    __tablename__ = "embedding_serving"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    model: Mapped[str] = mapped_column(String, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class EmbeddingFill(Base):
    __tablename__ = "embedding_fill"

    model: Mapped[str] = mapped_column(String, primary_key=True)
    after_id: Mapped[str | None] = mapped_column(String, nullable=True)
    found: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    done: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    pass_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()"), nullable=False
    )


class CorpusChunkVector(Base):
    __tablename__ = "corpus_chunk_vectors"

    chunk_id: Mapped[str] = mapped_column(String, ForeignKey("corpus_chunks.id", ondelete="CASCADE"), primary_key=True)
    model: Mapped[str] = mapped_column(String, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(PG_ARRAY(REAL), nullable=False)


class CorpusChunkReuse(Base):
    __tablename__ = "corpus_chunk_reuse"

    file_id: Mapped[str] = mapped_column(String, ForeignKey("corpus_files.id", ondelete="CASCADE"), primary_key=True)
    text_sha256: Mapped[str] = mapped_column(String, primary_key=True)
    model: Mapped[str] = mapped_column(String, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(PG_ARRAY(REAL), nullable=False)


class KnowledgeRepositoryChunkVector(Base):
    __tablename__ = "knowledge_repository_chunk_vectors"

    chunk_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("knowledge_repository_chunks.id", ondelete="CASCADE"), primary_key=True
    )
    model: Mapped[str] = mapped_column(String, primary_key=True)
    embedding: Mapped[list[float]] = mapped_column(PG_ARRAY(REAL), nullable=False)
