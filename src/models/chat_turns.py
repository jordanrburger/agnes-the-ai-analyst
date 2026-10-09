from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ChatOwner(Base):
    __tablename__ = "chat_owner"

    chat_id: Mapped[str] = mapped_column(String, ForeignKey("chat_sessions.id", ondelete="CASCADE"), primary_key=True)
    owner_gateway: Mapped[str] = mapped_column(String, nullable=False)
    generation: Mapped[int] = mapped_column(BigInteger, server_default=text("1"), nullable=False)
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    quiesce_generation: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    quiesce_sandbox_id: Mapped[str | None] = mapped_column(String, nullable=True)
    quiesce_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)


class ChatTurn(Base):
    __tablename__ = "chat_turns"
    __table_args__ = (
        CheckConstraint(
            "exec_state IN ('reserved', 'delivered', 'ambiguous', 'ended', 'quiesced')",
            name="ck_chat_turns_exec_state",
        ),
        CheckConstraint("evidence IN ('unknown', 'unverified', 'verified')", name="ck_chat_turns_evidence"),
        Index("idx_chat_turns_chat_seq", "chat_id", "seq"),
        Index(
            "idx_chat_turns_open",
            "chat_id",
            "seq",
            postgresql_where=text("exec_state IN ('reserved', 'delivered', 'ambiguous')"),
        ),
    )

    chat_id: Mapped[str] = mapped_column(String, ForeignKey("chat_sessions.id", ondelete="CASCADE"), primary_key=True)
    turn_id: Mapped[str] = mapped_column(String, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    generation: Mapped[int] = mapped_column(BigInteger, nullable=False)
    sandbox_id: Mapped[str | None] = mapped_column(String, nullable=True)
    user_email: Mapped[str] = mapped_column(String, nullable=False)
    exec_state: Mapped[str] = mapped_column(String, server_default=text("'reserved'"), nullable=False)
    exec_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    outcome_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    outcome_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    assistant_message_id: Mapped[str | None] = mapped_column(String, nullable=True)
    evidence: Mapped[str] = mapped_column(String, server_default=text("'unknown'"), nullable=False)
    evidence_source: Mapped[str | None] = mapped_column(String, nullable=True)
    evidence_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"), nullable=False)
