from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0185_agent_wallet"
down_revision: str | None = "0184_chat_upload_storage"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts(name: str) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("CURRENT_TIMESTAMP"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "wallets",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("address", sa.String(), nullable=False),
        sa.Column("network", sa.String(), nullable=False),
        sa.Column("chain_id", sa.BigInteger(), nullable=False),
        sa.Column("asset", sa.String(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("scan_cursor_block", sa.BigInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("scan_cursor_hash", sa.String(), nullable=True),
        sa.Column("scan_halted_reason", sa.Text(), nullable=True),
        sa.Column("retired_frozen", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("status IN ('active', 'frozen', 'retired')", name="ck_wallets_status"),
    )
    op.create_index(
        "uq_wallets_one_live",
        "wallets",
        [sa.text("(1)")],
        unique=True,
        postgresql_where=sa.text("status IN ('active', 'frozen')"),
    )

    op.create_table(
        "wallet_allowances",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("user_id", sa.String(), nullable=False),
        sa.Column("daily_atomic", sa.BigInteger(), nullable=False),
        sa.Column("monthly_atomic", sa.BigInteger(), nullable=False),
        sa.Column("frozen", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("set_by", sa.String(), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("user_id", name="uq_wallet_allowances_user"),
    )

    op.create_table(
        "spending_mandates",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("wallet_id", sa.String(), nullable=False),
        sa.Column("funding_user_id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("task", sa.Text(), nullable=False),
        sa.Column("amount_atomic", sa.BigInteger(), nullable=False),
        sa.Column("period", sa.String(), server_default=sa.text("'none'"), nullable=False),
        sa.Column("per_purchase_cap_atomic", sa.BigInteger(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'active'"), nullable=False),
        sa.Column("revoked_by", sa.String(), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["wallet_id"], ["wallets.id"], name="fk_spending_mandates_wallet"),
        sa.CheckConstraint("period IN ('none', 'monthly')", name="ck_spending_mandates_period"),
        sa.CheckConstraint("status IN ('active', 'revoked', 'expired')", name="ck_spending_mandates_status"),
    )
    op.create_index(
        "uq_spending_mandates_standing",
        "spending_mandates",
        ["agent_id", "funding_user_id"],
        unique=True,
        postgresql_where=sa.text("session_id IS NULL AND status = 'active'"),
    )
    op.create_index("ix_spending_mandates_agent", "spending_mandates", ["agent_id", "status"])
    op.create_index("ix_spending_mandates_funder", "spending_mandates", ["funding_user_id", "status"])

    op.create_table(
        "merchants",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("origin", sa.String(), nullable=False),
        sa.Column("pay_to", sa.String(), nullable=False),
        sa.Column("network", sa.String(), nullable=False),
        sa.Column("display_name", sa.String(), nullable=True),
        sa.Column("operator_claim", sa.Text(), nullable=True),
        sa.Column("manifest", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("manifest_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("first_seen_agent_id", sa.String(), nullable=True),
        sa.Column("status", sa.String(), server_default=sa.text("'observed'"), nullable=False),
        sa.Column("status_reason", sa.Text(), nullable=True),
        sa.Column("daily_atomic", sa.BigInteger(), nullable=True),
        sa.Column("monthly_atomic", sa.BigInteger(), nullable=True),
        sa.Column("published_max_atomic", sa.BigInteger(), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("status IN ('observed', 'blocked', 'promoted')", name="ck_merchants_status"),
        sa.UniqueConstraint("origin", "pay_to", "network", name="uq_merchants_identity"),
    )

    op.create_table(
        "wallet_purchases",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("wallet_id", sa.String(), nullable=False),
        sa.Column("mandate_id", sa.String(), nullable=False),
        sa.Column("merchant_id", sa.String(), nullable=True),
        sa.Column("funding_user_id", sa.String(), nullable=False),
        sa.Column("agent_id", sa.String(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("idempotency_key", sa.String(), nullable=False),
        sa.Column("method", sa.String(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("request_headers", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("request_body", sa.LargeBinary(), nullable=True),
        sa.Column("request_sha256", sa.String(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=True),
        sa.Column("expected_deliverable", sa.Text(), nullable=True),
        sa.Column("amount_atomic", sa.BigInteger(), nullable=False),
        sa.Column("state", sa.String(), server_default=sa.text("'reserved'"), nullable=False),
        sa.Column("refusal", sa.Text(), nullable=True),
        sa.Column("authorization", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("nonce", sa.String(), nullable=True),
        sa.Column("valid_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("send_attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("merchant_claim", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("response_status", sa.Integer(), nullable=True),
        sa.Column("response_headers", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("response_body", sa.LargeBinary(), nullable=True),
        sa.Column("response_sha256", sa.String(), nullable=True),
        sa.Column("response_truncated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("tx_hash", sa.String(), nullable=True),
        sa.Column("block_number", sa.BigInteger(), nullable=True),
        sa.Column(
            "reserved_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["wallet_id"], ["wallets.id"], name="fk_wallet_purchases_wallet"),
        sa.ForeignKeyConstraint(["mandate_id"], ["spending_mandates.id"], name="fk_wallet_purchases_mandate"),
        sa.ForeignKeyConstraint(["merchant_id"], ["merchants.id"], name="fk_wallet_purchases_merchant"),
        sa.CheckConstraint(
            "state IN ('reserved', 'signed', 'settled', 'released', 'refused')",
            name="ck_wallet_purchases_state",
        ),
        sa.CheckConstraint(
            "request_body IS NULL OR octet_length(request_body) <= 1048576",
            name="ck_wallet_purchases_request_body_size",
        ),
        sa.CheckConstraint(
            "response_body IS NULL OR octet_length(response_body) <= 10485760",
            name="ck_wallet_purchases_response_body_size",
        ),
        sa.UniqueConstraint("nonce", name="uq_wallet_purchases_nonce"),
        sa.UniqueConstraint("funding_user_id", "idempotency_key", name="uq_wallet_purchases_idempotency"),
    )
    op.create_index("ix_wallet_purchases_mandate_state", "wallet_purchases", ["mandate_id", "state"])
    op.create_index("ix_wallet_purchases_user_reserved", "wallet_purchases", ["funding_user_id", "reserved_at"])
    op.create_index("ix_wallet_purchases_merchant_reserved", "wallet_purchases", ["merchant_id", "reserved_at"])
    op.create_index("ix_wallet_purchases_state_reserved", "wallet_purchases", ["state", "reserved_at"])

    op.create_table(
        "wallet_chain_events",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("wallet_id", sa.String(), nullable=False),
        sa.Column("chain_id", sa.BigInteger(), nullable=False),
        sa.Column("tx_hash", sa.String(), nullable=False),
        sa.Column("log_index", sa.Integer(), nullable=False),
        sa.Column("block_number", sa.BigInteger(), nullable=False),
        sa.Column("block_hash", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("counterparty", sa.String(), nullable=True),
        sa.Column("amount_atomic", sa.BigInteger(), nullable=True),
        sa.Column("nonce", sa.String(), nullable=True),
        sa.Column("purchase_id", sa.String(), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "kind IN ('transfer_in', 'transfer_out', 'authorization_used', 'authorization_canceled')",
            name="ck_wallet_chain_events_kind",
        ),
        sa.UniqueConstraint("wallet_id", "chain_id", "tx_hash", "log_index", name="uq_wallet_chain_events_log"),
    )

    op.create_table(
        "wallet_journal",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("entry_group", sa.String(), nullable=False),
        sa.Column("account", sa.String(), nullable=False),
        sa.Column("amount_atomic", sa.BigInteger(), nullable=False),
        sa.Column("purchase_id", sa.String(), nullable=True),
        sa.Column("chain_event_id", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "kind IN ('topup', 'purchase', 'outflow_unexplained')",
            name="ck_wallet_journal_kind",
        ),
        sa.UniqueConstraint("chain_event_id", "account", name="uq_wallet_journal_event_account"),
    )
    op.create_index("ix_wallet_journal_group", "wallet_journal", ["entry_group"])
    op.create_index("ix_wallet_journal_account", "wallet_journal", ["account"])

    op.create_table(
        "wallet_notices",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("dedupe_key", sa.String(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("recipients", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "delivered_to", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column(
            "emailed_to", postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False
        ),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("dedupe_key", name="uq_wallet_notices_dedupe"),
    )


def downgrade() -> None:
    op.drop_table("wallet_notices")
    op.drop_index("ix_wallet_journal_account", table_name="wallet_journal")
    op.drop_index("ix_wallet_journal_group", table_name="wallet_journal")
    op.drop_table("wallet_journal")
    op.drop_table("wallet_chain_events")
    op.drop_index("ix_wallet_purchases_state_reserved", table_name="wallet_purchases")
    op.drop_index("ix_wallet_purchases_merchant_reserved", table_name="wallet_purchases")
    op.drop_index("ix_wallet_purchases_user_reserved", table_name="wallet_purchases")
    op.drop_index("ix_wallet_purchases_mandate_state", table_name="wallet_purchases")
    op.drop_table("wallet_purchases")
    op.drop_table("merchants")
    op.drop_index("ix_spending_mandates_funder", table_name="spending_mandates")
    op.drop_index("ix_spending_mandates_agent", table_name="spending_mandates")
    op.drop_index("uq_spending_mandates_standing", table_name="spending_mandates")
    op.drop_table("spending_mandates")
    op.drop_table("wallet_allowances")
    op.drop_index("uq_wallets_one_live", table_name="wallets")
    op.drop_table("wallets")
