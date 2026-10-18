from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import REAL, Boolean, DateTime, ForeignKey, Index, Integer, String, Text, false, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SessionTaxonomyNode(Base):
    __tablename__ = "session_taxonomy_nodes"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    level: Mapped[str] = mapped_column(String, nullable=False)
    parent_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("session_taxonomy_nodes.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str | None] = mapped_column(Text, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    name_pinned: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'active'"))
    merged_into_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("session_taxonomy_nodes.id", ondelete="SET NULL"), nullable=True
    )
    centroid: Mapped[list[float] | None] = mapped_column(ARRAY(REAL), nullable=True)
    named_centroid: Mapped[list[float] | None] = mapped_column(ARRAY(REAL), nullable=True)
    absent_cold_refits: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    named_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    last_run_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index("ix_session_taxonomy_nodes_level_status", "level", "status"),
        Index("ix_session_taxonomy_nodes_parent", "parent_id"),
    )


class SessionTaxonomyEvent(Base):
    __tablename__ = "session_taxonomy_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    node_id: Mapped[str] = mapped_column(
        String, ForeignKey("session_taxonomy_nodes.id", ondelete="CASCADE"), nullable=False
    )
    related_node_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("session_taxonomy_nodes.id", ondelete="SET NULL"), nullable=True
    )
    run_id: Mapped[str | None] = mapped_column(String, nullable=True)
    actor_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    before: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    after: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        Index("ix_session_taxonomy_events_created_at", "created_at"),
        Index("ix_session_taxonomy_events_node", "node_id"),
    )
