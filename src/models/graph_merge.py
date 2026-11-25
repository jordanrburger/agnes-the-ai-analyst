from __future__ import annotations

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, String
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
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


class NodeMatchKey(Base):
    __tablename__ = "node_match_keys"
    __table_args__ = (
        sa.PrimaryKeyConstraint("type", "key_kind", "key_value", "natural_key", name="pk_node_match_keys"),
        sa.Index("idx_node_match_keys_natural_key", "type", "natural_key"),
    )

    type: Mapped[str] = mapped_column(String, nullable=False)
    key_kind: Mapped[str] = mapped_column(String, nullable=False)
    key_value: Mapped[str] = mapped_column(String, nullable=False)
    natural_key: Mapped[str] = mapped_column(String, nullable=False)
    rule: Mapped[str] = mapped_column(String, nullable=False)
    automatic: Mapped[bool] = mapped_column(sa.Boolean, server_default=sa.text("true"), nullable=False)
    collections: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


class NodeMatchKeySource(Base):
    __tablename__ = "node_match_key_sources"
    __table_args__ = (
        sa.PrimaryKeyConstraint("type", "natural_key", "corpus_file_id", name="pk_node_match_key_sources"),
        sa.Index("idx_node_match_key_sources_file", "corpus_file_id"),
    )

    type: Mapped[str] = mapped_column(String, nullable=False)
    natural_key: Mapped[str] = mapped_column(String, nullable=False)
    corpus_file_id: Mapped[str] = mapped_column(
        String, ForeignKey("corpus_files.id", ondelete="CASCADE"), nullable=False
    )


class GraphKeepApart(Base):
    __tablename__ = "graph_keep_apart"
    __table_args__ = (
        sa.PrimaryKeyConstraint("apart_id", "side", "natural_key", name="pk_graph_keep_apart"),
        sa.CheckConstraint("side IN (0, 1)", name="ck_graph_keep_apart_side"),
        sa.Index("idx_graph_keep_apart_natural_key", "type", "natural_key"),
        sa.Index("idx_graph_keep_apart_merge_log", "merge_log_id"),
    )

    apart_id: Mapped[str] = mapped_column(String, nullable=False)
    side: Mapped[int] = mapped_column(sa.SmallInteger, nullable=False)
    type: Mapped[str] = mapped_column(String, nullable=False)
    natural_key: Mapped[str] = mapped_column(String, nullable=False)
    created_by: Mapped[str] = mapped_column(String, nullable=False)
    merge_log_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )
