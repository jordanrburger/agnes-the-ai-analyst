from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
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
            "exec_state IN ('pending', 'reserved', 'delivered', 'ambiguous', 'ended', 'quiesced')",
            name="ck_chat_turns_exec_state",
        ),
        CheckConstraint("evidence IN ('unknown', 'unverified', 'verified')", name="ck_chat_turns_evidence"),
        CheckConstraint(
            "admission_payload IS NULL OR (jsonb_typeof(admission_payload) = 'object' "
            "AND octet_length(admission_payload::text) <= 16384 "
            "AND admission_payload ?& ARRAY['v', 'actor_user_id', 'request_digest', 'dispatch', 'start_deadline_at', 'client_msg_id'] "
            "AND jsonb_typeof(admission_payload->'request_digest') = 'string' "
            "AND jsonb_typeof(admission_payload->'client_msg_id') = 'string' "
            "AND admission_payload->'v' = '1'::jsonb "
            "AND jsonb_typeof(admission_payload->'dispatch') = 'object' "
            "AND jsonb_typeof(admission_payload->'actor_user_id') = 'string' "
            "AND length(admission_payload->>'actor_user_id') BETWEEN 1 AND 128 "
            "AND admission_payload->>'request_digest' ~ '^[0-9a-f]{64}$' "
            "AND length(admission_payload->>'client_msg_id') BETWEEN 1 AND 128 "
            "AND jsonb_typeof(admission_payload->'start_deadline_at') = 'string')",
            name="ck_chat_turns_admission_payload",
        ),
        CheckConstraint(
            "(exec_state <> 'pending' OR (generation IS NULL AND sandbox_id IS NULL "
            "AND admission_payload IS NOT NULL AND outcome IS NULL AND evidence = 'unknown')) "
            "AND (generation IS NOT NULL OR (admission_payload IS NOT NULL AND sandbox_id IS NULL "
            "AND exec_state IN ('pending', 'ended')))",
            name="ck_chat_turns_admission_generation",
        ),
        Index(
            "idx_chat_turns_pending",
            "created_at",
            "chat_id",
            "seq",
            postgresql_where=text("exec_state = 'pending' AND outcome IS NULL"),
        ),
        Index(
            "uq_chat_turns_admission_receipt",
            "chat_id",
            text("(admission_payload->>'client_msg_id')"),
            unique=True,
            postgresql_where=text("admission_payload IS NOT NULL"),
        ),
        Index("idx_chat_turns_chat_seq", "chat_id", "seq"),
        Index(
            "idx_chat_turns_open",
            "chat_id",
            "seq",
            postgresql_where=text("exec_state IN ('reserved', 'delivered', 'ambiguous')"),
        ),
        Index(
            "idx_chat_turns_stop_pending",
            "stop_signalled_at",
            postgresql_where=text("stop_requested_at IS NOT NULL AND stop_confirmed_at IS NULL"),
        ),
    )

    chat_id: Mapped[str] = mapped_column(String, ForeignKey("chat_sessions.id", ondelete="CASCADE"), primary_key=True)
    turn_id: Mapped[str] = mapped_column(String, primary_key=True)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)
    generation: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    user_message_id: Mapped[str | None] = mapped_column(
        String, ForeignKey("chat_messages.id", name="fk_chat_turns_user_message", ondelete="SET NULL"), nullable=True
    )
    admission_payload: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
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
    stop_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stop_requested_by: Mapped[str | None] = mapped_column(String, nullable=True)
    stop_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stop_confirm_source: Mapped[str | None] = mapped_column(String, nullable=True)
    stop_signalled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    stop_signal_attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
