from __future__ import annotations

from datetime import datetime

from sqlalchemy import JSON, DateTime, Index, Integer, PrimaryKeyConstraint, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class MemorySignal(Base):
    __tablename__ = "memory_signals"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    thread_id: Mapped[str] = mapped_column(String, nullable=False)
    signal_ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    prompt_version: Mapped[int] = mapped_column(Integer, nullable=False)
    conversation_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    signal_kind: Mapped[str] = mapped_column(String, nullable=False)
    subject: Mapped[str] = mapped_column(String, nullable=False)
    statement: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    evidence_quote: Mapped[str] = mapped_column(Text, nullable=False, server_default="")
    evidence_turn_ids: Mapped[list | None] = mapped_column(JSON, nullable=True)
    audience_hint: Mapped[str | None] = mapped_column(String, nullable=True)
    entities: Mapped[list | None] = mapped_column(JSON, nullable=True)
    pii_findings: Mapped[list | None] = mapped_column(JSON, nullable=True)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        UniqueConstraint(
            "source", "thread_id", "signal_ordinal", "prompt_version", name="uq_memory_signals_conversation"
        ),
        Index("idx_memory_signals_kind_created", "signal_kind", "created_at"),
        Index("idx_memory_signals_conversation", "source", "thread_id"),
    )


class MemorySignalCapture(Base):
    __tablename__ = "memory_signal_captures"

    source: Mapped[str] = mapped_column(String, nullable=False)
    thread_id: Mapped[str] = mapped_column(String, nullable=False)
    prompt_version: Mapped[int] = mapped_column(Integer, nullable=False)
    conversation_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default="0")
    knowledge_signals: Mapped[list | None] = mapped_column(JSON, nullable=True)
    consumed_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("source", "thread_id", "prompt_version", name="pk_memory_signal_captures"),
        Index("idx_memory_signal_captures_status", "source", "prompt_version", "status"),
    )
