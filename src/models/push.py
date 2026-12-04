from __future__ import annotations

from datetime import datetime

from sqlalchemy import ARRAY, BigInteger, Boolean, DateTime, ForeignKey, Identity, Index, Integer, String, text
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class PushDevice(Base):
    __tablename__ = "push_devices"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    token_jti: Mapped[str] = mapped_column(String, nullable=False)
    platform: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'ios'"))
    topic: Mapped[str] = mapped_column(String, nullable=False)
    environment: Mapped[str] = mapped_column(String, nullable=False)
    device_token: Mapped[str] = mapped_column(String, nullable=False)
    binding_generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    bound_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    disabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    disabled_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    capabilities: Mapped[list[str]] = mapped_column(ARRAY(String), nullable=False, server_default=text("'{}'"))
    alert_level: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'everything'"))

    __table_args__ = (
        Index(
            "uq_push_devices_active_binding",
            "topic",
            "environment",
            "device_token",
            unique=True,
            postgresql_where=text("disabled_at IS NULL"),
        ),
        Index("ix_push_devices_user_active", "user_id", postgresql_where=text("disabled_at IS NULL")),
        Index("ix_push_devices_token_jti", "token_jti"),
    )


class PushDelivery(Base):
    __tablename__ = "push_deliveries"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    event_key: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    device_id: Mapped[str] = mapped_column(String, ForeignKey("push_devices.id", ondelete="CASCADE"), nullable=False)
    binding_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    target_id: Mapped[str | None] = mapped_column(String, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'queued'"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    apns_id: Mapped[str | None] = mapped_column(String, nullable=True)
    last_status: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    last_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claim_token: Mapped[str | None] = mapped_column(String, nullable=True)
    arm_generation: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    notification_id: Mapped[str | None] = mapped_column(String, nullable=True)
    generation: Mapped[int | None] = mapped_column(Integer, nullable=True)
    summarized: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    decide: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    card_summary: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        Index(
            "ix_push_deliveries_open",
            "status",
            "updated_at",
            postgresql_where=text("status IN ('queued', 'retry', 'sending')"),
        ),
        Index("uq_push_deliveries_event_device", "event_key", "device_id", unique=True),
        Index("ix_push_deliveries_device_session_sent", "device_id", "session_id", "kind", "sent_at"),
        Index("ix_push_deliveries_created", "created_at"),
        Index(
            "ix_push_deliveries_notification",
            "notification_id",
            "device_id",
            postgresql_where=text("notification_id IS NOT NULL"),
        ),
        Index(
            "ix_push_deliveries_unsummarized",
            "expires_at",
            "device_id",
            postgresql_where=text("summarized = false"),
        ),
    )


class PushInboxClosure(Base):
    __tablename__ = "push_inbox_closures"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    notification_id: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    not_before: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )

    __table_args__ = (Index("ix_push_inbox_closures_due", "not_before", "id"),)
