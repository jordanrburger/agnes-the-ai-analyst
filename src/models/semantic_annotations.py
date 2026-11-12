from __future__ import annotations

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text
from sqlalchemy import text as sql_text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SemanticAnnotation(Base):
    __tablename__ = "semantic_annotations"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    model_id: Mapped[str] = mapped_column(String, nullable=False)
    model_source: Mapped[str] = mapped_column(String, nullable=False)
    model_source_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    model_slug: Mapped[str] = mapped_column(String, nullable=False)
    address: Mapped[str] = mapped_column(String, nullable=False)
    upstream_id: Mapped[str | None] = mapped_column(String, nullable=True)
    op: Mapped[str] = mapped_column(String, nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    base_text: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    base_hash: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="active")
    status_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    proposal_id: Mapped[str | None] = mapped_column(String, nullable=True)
    supersedes_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sql_text("CURRENT_TIMESTAMP"), nullable=False
    )
    status_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=sql_text("CURRENT_TIMESTAMP"), nullable=False
    )
    model_missing_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("op IN ('append_caveat', 'replace_text')", name="ck_semantic_annotations_op"),
        CheckConstraint(
            "status IN ('active', 'suspended', 'orphaned', 'retired', 'superseded', 'landed')",
            name="ck_semantic_annotations_status",
        ),
        Index("idx_semantic_annotations_model_status", "model_id", "status"),
        Index(
            "uq_semantic_annotations_live_replace",
            sql_text("lower(address)"),
            unique=True,
            postgresql_where=sql_text("op = 'replace_text' AND status IN ('active', 'suspended')"),
        ),
    )
