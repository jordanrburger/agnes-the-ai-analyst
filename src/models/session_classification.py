from __future__ import annotations

from datetime import datetime

from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Identity, Index, Integer, String, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class SessionClassification(Base):
    __tablename__ = "session_classification"

    source: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    decision: Mapped[str] = mapped_column(String, nullable=False)
    thresholds_version: Mapped[int] = mapped_column(Integer, nullable=False)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    conversation_end: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    classified_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    override_decision: Mapped[str | None] = mapped_column(String, nullable=True)
    override_by: Mapped[str | None] = mapped_column(String, nullable=True)
    override_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    owner_restricted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    provider: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default="pending")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    error: Mapped[str | None] = mapped_column(String, nullable=True)
    error_mark: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    categories: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    extras: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    versions: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    checked: Mapped[list] = mapped_column(JSONB, nullable=False, server_default=text("'[]'::jsonb"))
    checked_chars: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    rated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    erase_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    content_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "decision in ('pending', 'normal', 'restrict', 'erase')", name="ck_session_classification_decision"
        ),
        CheckConstraint(
            "override_decision is null or override_decision in ('normal', 'restrict', 'erase')",
            name="ck_session_classification_override",
        ),
        CheckConstraint("status in ('pending', 'ok', 'error')", name="ck_session_classification_status"),
        Index("ix_session_classification_decision", "decision"),
        Index(
            "ix_session_classification_attention",
            "source",
            "thread_id",
            postgresql_where=text("content_seen_at IS NULL OR status = 'error'"),
        ),
        Index(
            "ix_session_classification_actions",
            text("(versions ->> 'actions')"),
            "source",
            "thread_id",
            postgresql_where=text("purged_at IS NULL AND rated_at IS NOT NULL"),
        ),
        Index(
            "ix_session_classification_erase_due",
            "erase_due_at",
            "thread_id",
            postgresql_where=text("purged_at IS NULL AND erase_due_at IS NOT NULL"),
        ),
    )


class SessionClassificationHistory(Base):
    __tablename__ = "session_classification_history"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    thread_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    rated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    provider: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False)
    categories: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    versions: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    decision: Mapped[str] = mapped_column(String, nullable=False)

    __table_args__ = (
        Index("ix_session_classification_history_thread", "source", "thread_id"),
        Index("ix_session_classification_history_rated", "rated_at", "id"),
        Index("ix_session_classification_history_user", "user_id", "rated_at", "id"),
    )


class SessionSensitivityState(Base):
    __tablename__ = "session_sensitivity_state"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
