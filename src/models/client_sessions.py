from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    false,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


class ClientSession(Base):
    __tablename__ = "client_sessions"
    mirrored_from: Mapped[str | None] = mapped_column(String, nullable=True)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    client: Mapped[str] = mapped_column(String, nullable=False)
    client_session_id: Mapped[str] = mapped_column(String, nullable=False)
    part: Mapped[date] = mapped_column(Date, nullable=False)
    owner_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_source: Mapped[str | None] = mapped_column(String, nullable=True)
    identity_id: Mapped[str | None] = mapped_column(String, nullable=True)
    legacy_key: Mapped[str | None] = mapped_column(String, nullable=True, unique=True)
    has_telemetry: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    has_file: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())
    first_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_event_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    events: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    projected_revision: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    os_type: Mapped[str | None] = mapped_column(String, nullable=True)
    organization_id: Mapped[str | None] = mapped_column(String, nullable=True)
    folder: Mapped[str | None] = mapped_column(String, nullable=True)
    last_telemetry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    projection_dirty_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    projection_full: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=false())

    __table_args__ = (
        UniqueConstraint("client", "client_session_id", name="uq_client_sessions_client_session"),
        Index("ix_client_sessions_owner_last", "owner_user_id", "last_received_at"),
        Index("ix_client_sessions_identity", "identity_id"),
        Index("ix_client_sessions_last_received", "last_received_at"),
    )


class ClientSessionProjection(Base):
    __tablename__ = "client_session_projections"

    session_id: Mapped[str] = mapped_column(
        String, ForeignKey("client_sessions.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(BigInteger, nullable=False)
    checkpoint_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    session_file: Mapped[str] = mapped_column(String, nullable=False)
    owner_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    username: Mapped[str | None] = mapped_column(String, nullable=True)
    processor_version: Mapped[int] = mapped_column(Integer, nullable=False)
    lookup_fingerprint: Mapped[str] = mapped_column(String, nullable=False)
    state: Mapped[dict] = mapped_column(JSONB, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, server_default=text("now()"))


class ClientSessionEvent(Base):
    __tablename__ = "client_session_events"

    part: Mapped[date] = mapped_column(Date, primary_key=True)
    session_id: Mapped[str] = mapped_column(String, primary_key=True)
    event_key: Mapped[str] = mapped_column(String, primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    rank: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    seq: Mapped[int] = mapped_column(BigInteger, nullable=False, server_default=text("0"))
    kind: Mapped[str] = mapped_column(String, nullable=False)
    model: Mapped[str | None] = mapped_column(String, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cache_read_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    cache_write_tokens: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    agent: Mapped[str | None] = mapped_column(String, nullable=True)
    tool_name: Mapped[str | None] = mapped_column(String, nullable=True)
    ref: Mapped[str | None] = mapped_column(String, nullable=True)
    is_error: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    attrs: Mapped[dict] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    content: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(String, nullable=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    telemetry_row: Mapped[dict | None] = mapped_column(JSONB, nullable=True)

    __table_args__ = (
        Index("ix_client_session_events_order", "session_id", "occurred_at", "rank", "seq"),
        Index("ix_client_session_events_ref", "session_id", "ref", postgresql_where=text("ref IS NOT NULL")),
        {"postgresql_partition_by": "RANGE (part)"},
    )


class ClientIdentity(Base):
    __tablename__ = "client_identities"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    value: Mapped[str] = mapped_column(String, nullable=False)
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    assigned_by: Mapped[str | None] = mapped_column(String, nullable=True)
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    hint_user_email: Mapped[str | None] = mapped_column(String, nullable=True)
    hint_agnes_user: Mapped[str | None] = mapped_column(String, nullable=True)
    hint_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    admin_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (UniqueConstraint("kind", "value", name="uq_client_identities_kind_value"),)


class TelemetryBatch(Base):
    __tablename__ = "telemetry_batches"

    received_on: Mapped[date] = mapped_column(Date, primary_key=True)
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    signal: Mapped[str] = mapped_column(String, nullable=False)
    token_id: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    body: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    session_refs: Mapped[list[str] | None] = mapped_column(ARRAY(String), nullable=True)

    __table_args__ = (
        Index(
            "ix_telemetry_batches_session_refs",
            "session_refs",
            postgresql_using="gin",
            postgresql_where=text("session_refs IS NOT NULL"),
        ),
        {"postgresql_partition_by": "RANGE (received_on)"},
    )


class PrivateClientSession(Base):
    __tablename__ = "private_client_sessions"

    client_session_id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    marked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    batches_purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (Index("ix_private_client_sessions_user", "user_id"),)


class OtlpInboxRow(Base):
    __tablename__ = "otlp_inbox"

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    signal: Mapped[str] = mapped_column(String, nullable=False)
    token_id: Mapped[str | None] = mapped_column(String, nullable=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    folder: Mapped[str | None] = mapped_column(String, nullable=True)
    encoding: Mapped[str | None] = mapped_column(String, nullable=True)
    body: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, server_default=text("'pending'"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    claim_token: Mapped[str | None] = mapped_column(String, nullable=True)
    claimed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    failed_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    failed_version: Mapped[str | None] = mapped_column(String, nullable=True)

    __table_args__ = (
        CheckConstraint("state in ('pending', 'failed')", name="ck_otlp_inbox_state"),
        Index(
            "ix_otlp_inbox_pending",
            "id",
            postgresql_include=["size_bytes"],
            postgresql_where=text("state = 'pending'"),
        ),
        Index("ix_otlp_inbox_failed", "received_at", postgresql_where=text("state = 'failed'")),
        Index("ix_otlp_inbox_user", "user_id"),
    )
