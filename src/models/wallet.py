from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db_pg import Base


def _ts() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False)


class Wallet(Base):
    __tablename__ = "wallets"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    address: Mapped[str] = mapped_column(String, nullable=False)
    network: Mapped[str] = mapped_column(String, nullable=False)
    chain_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    asset: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[str] = mapped_column(String, server_default=text("'active'"), nullable=False)
    scan_cursor_block: Mapped[int] = mapped_column(BigInteger, server_default=text("0"), nullable=False)
    scan_cursor_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    scan_halted_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    retired_frozen: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    status_changed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    scan_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scan_cursor_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scan_failure: Mapped[str | None] = mapped_column(String, nullable=True)
    scan_failed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    scan_failure_detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("status IN ('active', 'frozen', 'retired')", name="ck_wallets_status"),
        Index(
            "uq_wallets_one_live",
            text("(1)"),
            unique=True,
            postgresql_where=text("status IN ('active', 'frozen')"),
        ),
    )


class WalletAllowance(Base):
    __tablename__ = "wallet_allowances"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, nullable=False)
    daily_atomic: Mapped[int] = mapped_column(BigInteger, nullable=False)
    monthly_atomic: Mapped[int] = mapped_column(BigInteger, nullable=False)
    frozen: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    set_by: Mapped[str] = mapped_column(String, nullable=False)
    frozen_by: Mapped[str | None] = mapped_column(String, nullable=True)
    frozen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    frozen_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (UniqueConstraint("user_id", name="uq_wallet_allowances_user"),)


class SpendingMandate(Base):
    __tablename__ = "spending_mandates"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    wallet_id: Mapped[str] = mapped_column(String, nullable=False)
    funding_user_id: Mapped[str] = mapped_column(String, nullable=False)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    task: Mapped[str] = mapped_column(Text, nullable=False)
    amount_atomic: Mapped[int] = mapped_column(BigInteger, nullable=False)
    period: Mapped[str] = mapped_column(String, server_default=text("'none'"), nullable=False)
    per_purchase_cap_atomic: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String, server_default=text("'active'"), nullable=False)
    revoked_by: Mapped[str | None] = mapped_column(String, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    revision: Mapped[int] = mapped_column(Integer, server_default=text("1"), nullable=False)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        ForeignKeyConstraint(["wallet_id"], ["wallets.id"], name="fk_spending_mandates_wallet"),
        CheckConstraint("period IN ('none', 'monthly')", name="ck_spending_mandates_period"),
        CheckConstraint("status IN ('active', 'revoked', 'expired')", name="ck_spending_mandates_status"),
        Index(
            "uq_spending_mandates_standing",
            "agent_id",
            "funding_user_id",
            unique=True,
            postgresql_where=text("session_id IS NULL AND status = 'active'"),
        ),
        Index("ix_spending_mandates_agent", "agent_id", "status"),
        Index("ix_spending_mandates_funder", "funding_user_id", "status"),
    )


class SpendingMandateSpender(Base):
    __tablename__ = "spending_mandate_spenders"

    mandate_id: Mapped[str] = mapped_column(String, primary_key=True)
    principal_type: Mapped[str] = mapped_column(String, primary_key=True)
    principal_id: Mapped[str] = mapped_column(String, primary_key=True)
    added_by: Mapped[str] = mapped_column(String, nullable=False)
    added_at: Mapped[datetime] = _ts()

    __table_args__ = (
        ForeignKeyConstraint(
            ["mandate_id"], ["spending_mandates.id"], name="fk_mandate_spenders_mandate", ondelete="CASCADE"
        ),
        CheckConstraint("principal_type IN ('user', 'group')", name="ck_mandate_spenders_type"),
        Index("ix_mandate_spenders_principal", "principal_type", "principal_id"),
    )


class Merchant(Base):
    __tablename__ = "merchants"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    origin: Mapped[str] = mapped_column(String, nullable=False)
    pay_to: Mapped[str] = mapped_column(String, nullable=False)
    network: Mapped[str] = mapped_column(String, nullable=False)
    display_name: Mapped[str | None] = mapped_column(String, nullable=True)
    operator_claim: Mapped[str | None] = mapped_column(Text, nullable=True)
    manifest: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    manifest_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_seen_agent_id: Mapped[str | None] = mapped_column(String, nullable=True)
    status: Mapped[str] = mapped_column(String, server_default=text("'observed'"), nullable=False)
    status_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    daily_atomic: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    monthly_atomic: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    published_max_atomic: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    status_changed_by: Mapped[str | None] = mapped_column(String, nullable=True)
    status_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("status IN ('observed', 'blocked', 'promoted')", name="ck_merchants_status"),
        UniqueConstraint("origin", "pay_to", "network", name="uq_merchants_identity"),
    )


class WalletPurchase(Base):
    __tablename__ = "wallet_purchases"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    wallet_id: Mapped[str] = mapped_column(String, nullable=False)
    mandate_id: Mapped[str] = mapped_column(String, nullable=False)
    merchant_id: Mapped[str | None] = mapped_column(String, nullable=True)
    funding_user_id: Mapped[str] = mapped_column(String, nullable=False)
    spent_by_user_id: Mapped[str] = mapped_column(String, nullable=False)
    agent_id: Mapped[str] = mapped_column(String, nullable=False)
    session_id: Mapped[str | None] = mapped_column(String, nullable=True)
    turn_id: Mapped[str | None] = mapped_column(String, nullable=True)
    idempotency_key: Mapped[str] = mapped_column(String, nullable=False)
    method: Mapped[str] = mapped_column(String, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    request_headers: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    request_body: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    request_sha256: Mapped[str] = mapped_column(String, nullable=False)
    purpose: Mapped[str | None] = mapped_column(Text, nullable=True)
    expected_deliverable: Mapped[str | None] = mapped_column(Text, nullable=True)
    amount_atomic: Mapped[int] = mapped_column(BigInteger, nullable=False)
    state: Mapped[str] = mapped_column(String, server_default=text("'reserved'"), nullable=False)
    refusal: Mapped[str | None] = mapped_column(Text, nullable=True)
    authorization: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    nonce: Mapped[str | None] = mapped_column(String, nullable=True)
    valid_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    send_attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"), nullable=False)
    merchant_claim: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    response_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    response_headers: Mapped[Any | None] = mapped_column(JSONB, nullable=True)
    response_body: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    response_sha256: Mapped[str | None] = mapped_column(String, nullable=True)
    response_truncated: Mapped[bool] = mapped_column(Boolean, server_default=text("false"), nullable=False)
    tx_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    block_number: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    kind: Mapped[str] = mapped_column(String, server_default=text("'fetch'"), nullable=False)
    access_credential_id: Mapped[str | None] = mapped_column(String, nullable=True)
    response_size: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    reserved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("CURRENT_TIMESTAMP"), nullable=False
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    first_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        ForeignKeyConstraint(["wallet_id"], ["wallets.id"], name="fk_wallet_purchases_wallet"),
        ForeignKeyConstraint(["mandate_id"], ["spending_mandates.id"], name="fk_wallet_purchases_mandate"),
        ForeignKeyConstraint(["merchant_id"], ["merchants.id"], name="fk_wallet_purchases_merchant"),
        CheckConstraint(
            "state IN ('reserved', 'signed', 'settled', 'released', 'refused')",
            name="ck_wallet_purchases_state",
        ),
        CheckConstraint(
            "request_body IS NULL OR octet_length(request_body) <= 1048576",
            name="ck_wallet_purchases_request_body_size",
        ),
        CheckConstraint(
            "response_body IS NULL OR octet_length(response_body) <= 10485760",
            name="ck_wallet_purchases_response_body_size",
        ),
        CheckConstraint("kind IN ('fetch', 'access')", name="ck_wallet_purchases_kind"),
        CheckConstraint(
            "(kind = 'access') = (access_credential_id IS NOT NULL)", name="ck_wallet_purchases_access_link"
        ),
        UniqueConstraint("nonce", name="uq_wallet_purchases_nonce"),
        UniqueConstraint("access_credential_id", name="uq_wallet_purchases_access_credential"),
        UniqueConstraint("spent_by_user_id", "idempotency_key", name="uq_wallet_purchases_idempotency"),
        Index("ix_wallet_purchases_mandate_state", "mandate_id", "state"),
        Index("ix_wallet_purchases_user_reserved", "funding_user_id", "reserved_at"),
        Index("ix_wallet_purchases_merchant_reserved", "merchant_id", "reserved_at"),
        Index("ix_wallet_purchases_state_reserved", "state", "reserved_at"),
        Index("ix_wallet_purchases_reserved_id", text("reserved_at DESC"), text("id DESC")),
        Index("ix_wallet_purchases_amount_id", text("amount_atomic DESC"), text("id DESC")),
        Index("ix_wallet_purchases_session_turn", "session_id", "turn_id"),
    )


class WalletChainEvent(Base):
    __tablename__ = "wallet_chain_events"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    wallet_id: Mapped[str] = mapped_column(String, nullable=False)
    chain_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tx_hash: Mapped[str] = mapped_column(String, nullable=False)
    log_index: Mapped[int] = mapped_column(Integer, nullable=False)
    block_number: Mapped[int] = mapped_column(BigInteger, nullable=False)
    block_hash: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    counterparty: Mapped[str | None] = mapped_column(String, nullable=True)
    amount_atomic: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    nonce: Mapped[str | None] = mapped_column(String, nullable=True)
    purchase_id: Mapped[str | None] = mapped_column(String, nullable=True)
    block_time: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint(
            "kind IN ('transfer_in', 'transfer_out', 'authorization_used', 'authorization_canceled')",
            name="ck_wallet_chain_events_kind",
        ),
        UniqueConstraint("wallet_id", "chain_id", "tx_hash", "log_index", name="uq_wallet_chain_events_log"),
    )


class WalletJournalEntry(Base):
    __tablename__ = "wallet_journal"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    entry_group: Mapped[str] = mapped_column(String, nullable=False)
    account: Mapped[str] = mapped_column(String, nullable=False)
    amount_atomic: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purchase_id: Mapped[str | None] = mapped_column(String, nullable=True)
    chain_event_id: Mapped[str | None] = mapped_column(String, nullable=True)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    recorded_at: Mapped[datetime] = _ts()
    time_basis: Mapped[str] = mapped_column(String, server_default=text("'recorded'"), nullable=False)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint(
            "kind IN ('topup', 'purchase', 'outflow_unexplained')",
            name="ck_wallet_journal_kind",
        ),
        CheckConstraint("time_basis IN ('chain', 'recorded')", name="ck_wallet_journal_time_basis"),
        UniqueConstraint("chain_event_id", "account", name="uq_wallet_journal_event_account"),
        Index("ix_wallet_journal_group", "entry_group"),
        Index("ix_wallet_journal_account", "account"),
        Index("ix_wallet_journal_account_occurred", "account", "occurred_at", "id"),
    )


class WalletNotice(Base):
    __tablename__ = "wallet_notices"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    dedupe_key: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False)
    recipients: Mapped[Any] = mapped_column(JSONB, nullable=False)
    payload: Mapped[Any] = mapped_column(JSONB, nullable=False)
    delivered_to: Mapped[Any] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    emailed_to: Mapped[Any] = mapped_column(JSONB, server_default=text("'[]'::jsonb"), nullable=False)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    claimed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    acknowledged_by: Mapped[str | None] = mapped_column(String, nullable=True)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_by: Mapped[str | None] = mapped_column(String, nullable=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = _ts()
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (UniqueConstraint("dedupe_key", name="uq_wallet_notices_dedupe"),)


class WalletNoticeSettings(Base):
    __tablename__ = "wallet_notice_settings"

    user_id: Mapped[str] = mapped_column(String, primary_key=True)
    email_mode: Mapped[str] = mapped_column(Text, nullable=False)
    muted_kinds: Mapped[list[str]] = mapped_column(
        ARRAY(Text), nullable=False, server_default=text("'{}'::text[]")
    )
    updated_at: Mapped[datetime] = _ts()

    __table_args__ = (
        CheckConstraint("email_mode IN ('all', 'urgent', 'none')", name="ck_wallet_notice_settings_email_mode"),
    )


class X402Service(Base):
    __tablename__ = "x402_services"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    resource: Mapped[str] = mapped_column(Text, nullable=False)
    method: Mapped[str] = mapped_column(String, nullable=False)
    network: Mapped[str] = mapped_column(String, nullable=False)
    description: Mapped[str] = mapped_column(Text, server_default=text("''"), nullable=False)
    asset: Mapped[str] = mapped_column(String, nullable=False)
    pay_to: Mapped[str] = mapped_column(String, nullable=False)
    scheme: Mapped[str] = mapped_column(String, nullable=False)
    amount_atomic: Mapped[int] = mapped_column(BigInteger, nullable=False)
    max_timeout_s: Mapped[int | None] = mapped_column(Integer, nullable=True)
    last_updated: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    raw: Mapped[Any] = mapped_column(JSONB, server_default=text("'{}'::jsonb"), nullable=False)
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)

    __table_args__ = (
        UniqueConstraint(
            "synced_at", "resource", "method", "network", name="uq_x402_services_run_resource_method_network"
        ),
        Index("ix_x402_services_run_network_amount", "synced_at", "network", "asset", "amount_atomic"),
    )


class X402CatalogSync(Base):
    __tablename__ = "x402_catalog_sync"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_failure_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    item_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    updated_at: Mapped[datetime] = _ts()
