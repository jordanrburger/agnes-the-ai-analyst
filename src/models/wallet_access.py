from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base

CREDENTIAL_FAILURE_REASONS = (
    "abandoned",
    "purchase_refused",
    "purchase_released",
    "delivery_unrecoverable",
    "extraction_failed",
    "validation_failed",
    "operation_lost",
)
UNPAID_FAILURE_REASONS = frozenset({"abandoned", "purchase_refused", "purchase_released"})
CREDENTIAL_KINDS = ("person_session", "person_pat", "agent_session", "agent_pat", "mcp_bridge", "admin_test")
USAGE_OUTCOMES = ("ok", "denied", "upstream_error", "timeout", "cancelled", "unknown")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False)


def _opt_ts() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True), nullable=True)


class PurchasedAccess(Base):
    __tablename__ = "purchased_access"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    adapter: Mapped[str] = mapped_column(String, nullable=False)
    buying_agent_id: Mapped[str] = mapped_column(String, nullable=False)
    manager_user_id: Mapped[str] = mapped_column(String, nullable=False)
    mcp_source_id: Mapped[str] = mapped_column(String, nullable=False)
    projection_enabled: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    status: Mapped[str] = mapped_column(String, server_default=text("'provisioning'"), nullable=False)
    share_everyone: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    sharing_locked_by: Mapped[str | None] = mapped_column(String, nullable=True)
    sharing_locked_at: Mapped[datetime | None] = _opt_ts()
    revoked_by: Mapped[str | None] = mapped_column(String, nullable=True)
    revoked_at: Mapped[datetime | None] = _opt_ts()
    revoked_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    expires_at: Mapped[datetime | None] = _opt_ts()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint(
            _in("status", ("provisioning", "active", "provisioning_failed", "failed", "expired", "revoked")),
            name="ck_purchased_access_status",
        ),
        UniqueConstraint("mcp_source_id", name="uq_purchased_access_mcp_source"),
        Index("ix_purchased_access_owner", "buying_agent_id", "manager_user_id"),
        Index("ix_purchased_access_funder", "manager_user_id", "status"),
        Index("ix_purchased_access_status_expires", "status", "expires_at"),
    )


class PurchasedAccessGroup(Base):
    __tablename__ = "purchased_access_groups"

    access_id: Mapped[str] = mapped_column(String, nullable=False)
    group_id: Mapped[str] = mapped_column(String, nullable=False)
    added_by: Mapped[str] = mapped_column(String, nullable=False)
    added_at: Mapped[datetime] = _ts()

    __table_args__ = (
        PrimaryKeyConstraint("access_id", "group_id", name="pk_purchased_access_groups"),
        Index("ix_purchased_access_groups_group", "group_id"),
    )


class AccessCredential(Base):
    __tablename__ = "access_credentials"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    access_id: Mapped[str] = mapped_column(String, nullable=False)
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    payer_user_id: Mapped[str] = mapped_column(String, nullable=False)
    spent_by_user_id: Mapped[str] = mapped_column(String, nullable=False)
    mandate_id: Mapped[str | None] = mapped_column(String, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String, nullable=False)
    fingerprint: Mapped[str] = mapped_column(String, nullable=False)
    amount_atomic: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String, server_default=text("'pending'"), nullable=False)
    operation_token: Mapped[str] = mapped_column(String, nullable=False)
    operation_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    failure_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    expires_at: Mapped[datetime | None] = _opt_ts()
    cleanup_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    activated_at: Mapped[datetime | None] = _opt_ts()
    balance_atomic: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    balance_status: Mapped[str | None] = mapped_column(String, nullable=True)
    balance_observed_at: Mapped[datetime | None] = _opt_ts()
    recovery_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    recovery_expires_at: Mapped[datetime | None] = _opt_ts()
    credential_stored: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    projection_done: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    scrub_until: Mapped[datetime | None] = _opt_ts()
    credential_cleaned_at: Mapped[datetime | None] = _opt_ts()
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint(
            _in("status", ("pending", "active", "superseded", "failed")), name="ck_access_credentials_status"
        ),
        CheckConstraint(
            "failure_reason IS NULL OR " + _in("failure_reason", CREDENTIAL_FAILURE_REASONS),
            name="ck_access_credentials_failure_reason",
        ),
        CheckConstraint(
            "balance_status IS NULL OR " + _in("balance_status", ("ok", "unknown")),
            name="ck_access_credentials_balance_status",
        ),
        CheckConstraint("generation >= 1", name="ck_access_credentials_generation"),
        CheckConstraint("amount_atomic > 0", name="ck_access_credentials_amount"),
        UniqueConstraint("access_id", "generation", name="uq_access_credentials_generation"),
        UniqueConstraint("spent_by_user_id", "idempotency_key", name="uq_access_credentials_idempotency"),
        Index(
            "uq_access_credentials_one_active",
            "access_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "uq_access_credentials_one_pending",
            "access_id",
            unique=True,
            postgresql_where=text("status = 'pending'"),
        ),
        Index("ix_access_credentials_status_lease", "status", "operation_expires_at"),
        Index("ix_access_credentials_cleanup", "cleanup_after"),
        Index("ix_access_credentials_payer", "payer_user_id"),
        Index(
            "ix_access_credentials_recovery_expiry",
            "recovery_expires_at",
            postgresql_where=text("recovery_status IS NOT NULL"),
        ),
    )


class AccessUsage(Base):
    __tablename__ = "access_usage"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    access_id: Mapped[str] = mapped_column(String, nullable=False)
    credential_id: Mapped[str | None] = mapped_column(String, nullable=True)
    purchase_id: Mapped[str | None] = mapped_column(String, nullable=True)
    mcp_source_id: Mapped[str | None] = mapped_column(String, nullable=True)
    tool: Mapped[str] = mapped_column(String, nullable=False)
    caller_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    funding_user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    credential_kind: Mapped[str] = mapped_column(String, nullable=False)
    reported_transport: Mapped[str | None] = mapped_column(String, nullable=True)
    authorization_basis: Mapped[Any] = mapped_column(JSONB, server_default=text("'{}'::jsonb"), nullable=False)
    state: Mapped[str] = mapped_column(String, server_default=text("'started'"), nullable=False)
    outcome: Mapped[str | None] = mapped_column(String, nullable=True)
    error_code: Mapped[str | None] = mapped_column(String, nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    finished_at: Mapped[datetime | None] = _opt_ts()
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint(_in("credential_kind", CREDENTIAL_KINDS), name="ck_access_usage_credential_kind"),
        CheckConstraint(_in("state", ("started", "finished")), name="ck_access_usage_state"),
        CheckConstraint("outcome IS NULL OR " + _in("outcome", USAGE_OUTCOMES), name="ck_access_usage_outcome"),
        Index("ix_access_usage_access_started", "access_id", "started_at"),
        Index("ix_access_usage_state_started", "state", "started_at"),
        Index("ix_access_usage_caller_started", "caller_user_id", "started_at"),
        Index("ix_access_usage_agent_started", "agent_id", "started_at"),
    )
