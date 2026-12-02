from __future__ import annotations

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

CHAT_ADMIN_CHANGE_STATES = ("pending", "approved", "executed", "failed", "declined", "expired")


class ChatAdminChange(Base):
    __tablename__ = "chat_admin_changes"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    chat_session_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    category: Mapped[str] = mapped_column(String, nullable=False)
    policy: Mapped[str] = mapped_column(String, nullable=False)
    ask_reason: Mapped[list | dict | None] = mapped_column(JSONB, nullable=True)
    initiator: Mapped[str] = mapped_column(String, nullable=False)
    tool_name: Mapped[str | None] = mapped_column(String, nullable=True)
    method: Mapped[str] = mapped_column(String, nullable=False)
    path: Mapped[str] = mapped_column(String, nullable=False)
    route_template: Mapped[str | None] = mapped_column(String, nullable=True)
    content_type: Mapped[str | None] = mapped_column(String, nullable=True)
    request_digest: Mapped[str] = mapped_column(String, nullable=False)
    request_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    preview: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    state: Mapped[str] = mapped_column(String, nullable=False)
    state_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    decided_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    execution_jti: Mapped[str | None] = mapped_column(String, nullable=True)
    execution_started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    executed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    result_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    result_content_type: Mapped[str | None] = mapped_column(String, nullable=True)
    result_encrypted: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    result_truncated: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    result_read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint("policy IN ('allow', 'ask')", name="ck_chat_admin_changes_policy"),
        CheckConstraint(
            "state IN ('pending', 'approved', 'executed', 'failed', 'declined', 'expired')",
            name="ck_chat_admin_changes_state",
        ),
        UniqueConstraint("execution_jti", name="uq_chat_admin_changes_execution_jti"),
        Index(
            "uq_chat_admin_changes_pending_digest",
            "chat_session_id",
            "request_digest",
            unique=True,
            postgresql_where=text("state = 'pending'"),
        ),
        Index("ix_chat_admin_changes_user_created", "user_id", "created_at"),
        Index("ix_chat_admin_changes_state_expires", "state", "expires_at"),
    )


class ChatOutsideContent(Base):
    __tablename__ = "chat_outside_content"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, nullable=False)
    source_kind: Mapped[str] = mapped_column(String, nullable=False)
    source_label: Mapped[str] = mapped_column(String, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cleared_by_user_id: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index(
            "uq_chat_outside_content_uncleared",
            "session_id",
            "source_kind",
            "source_label",
            unique=True,
            postgresql_where=text("cleared_at IS NULL"),
        ),
    )


class ChatOutsideValue(Base):
    __tablename__ = "chat_outside_values"

    session_id: Mapped[str] = mapped_column(String, nullable=False)
    value_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    source_kind: Mapped[str] = mapped_column(String, nullable=False)
    source_label: Mapped[str] = mapped_column(String, nullable=False)
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (
        PrimaryKeyConstraint("session_id", "value_hash", name="pk_chat_outside_values"),
        CheckConstraint("octet_length(value_hash) = 8", name="ck_chat_outside_values_hash_len"),
    )
