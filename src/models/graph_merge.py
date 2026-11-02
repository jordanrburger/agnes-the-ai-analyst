"""SQLAlchemy models for the Knowledge Graph merge log."""

from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class GraphMergeLog(Base):
    __tablename__ = "graph_merge_log"
    __table_args__ = (
        sa.UniqueConstraint("seq", name="uq_graph_merge_log_seq"),
        sa.CheckConstraint("kind IN ('merge', 'separate')", name="ck_graph_merge_log_kind"),
        sa.Index("idx_graph_merge_log_canonical_id", "canonical_id"),
        sa.Index("idx_graph_merge_log_merged_id", "merged_id"),
    )

    id: Mapped[str] = mapped_column(String, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(always=True), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    canonical_id: Mapped[str] = mapped_column(String, nullable=False)
    merged_id: Mapped[str] = mapped_column(String, nullable=False)
    node_type: Mapped[str] = mapped_column(String, nullable=False)
    snapshot: Mapped[dict] = mapped_column(JSONB, nullable=False)
    counts: Mapped[dict] = mapped_column(JSONB, server_default=sa.text("'{}'::jsonb"), nullable=False)
    applied_by: Mapped[str] = mapped_column(String, nullable=False)
    applied_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
    stats_rebuilt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    undone_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    undone_by: Mapped[str | None] = mapped_column(String, nullable=True)
    restored_node_id: Mapped[str | None] = mapped_column(String, nullable=True)


class GraphMergeRetainedClaim(Base):
    __tablename__ = "graph_merge_retained_claims"
    __table_args__ = (
        sa.Index("idx_graph_merge_retained_claims_merge_id", "merge_id"),
        sa.Index("idx_graph_merge_retained_claims_file_id", "corpus_file_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    merge_id: Mapped[str] = mapped_column(String, ForeignKey("graph_merge_log.id", ondelete="CASCADE"), nullable=False)
    corpus_file_id: Mapped[str] = mapped_column(
        String, ForeignKey("corpus_files.id", ondelete="CASCADE"), nullable=False
    )
    slot: Mapped[str] = mapped_column(String, nullable=False)
    claim: Mapped[dict] = mapped_column(JSONB, nullable=False)
