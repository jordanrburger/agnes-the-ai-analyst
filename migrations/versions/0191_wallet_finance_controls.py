from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0191_wallet_finance_controls"
down_revision: str | None = "0190_artifact_content_systems"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TS = sa.DateTime(timezone=True)

_NULLABLE_COLUMNS: tuple[tuple[str, str, sa.types.TypeEngine], ...] = (
    ("wallets", "status_changed_by", sa.String()),
    ("wallets", "status_changed_at", _TS),
    ("wallets", "status_reason", sa.Text()),
    ("wallets", "scan_checked_at", _TS),
    ("wallet_allowances", "frozen_by", sa.String()),
    ("wallet_allowances", "frozen_at", _TS),
    ("wallet_allowances", "frozen_reason", sa.Text()),
    ("spending_mandates", "revoked_at", _TS),
    ("spending_mandates", "revoke_reason", sa.Text()),
    ("merchants", "status_changed_by", sa.String()),
    ("merchants", "status_changed_at", _TS),
    ("wallet_purchases", "signed_at", _TS),
    ("wallet_purchases", "first_sent_at", _TS),
    ("wallet_purchases", "last_sent_at", _TS),
    ("wallet_chain_events", "block_time", _TS),
    ("wallet_notices", "acknowledged_by", sa.String()),
    ("wallet_notices", "acknowledged_at", _TS),
    ("wallet_notices", "resolved_by", sa.String()),
    ("wallet_notices", "resolved_at", _TS),
    ("wallet_notices", "resolution_note", sa.Text()),
)


def upgrade() -> None:
    for table, column, type_ in _NULLABLE_COLUMNS:
        op.add_column(table, sa.Column(column, type_, nullable=True))

    op.add_column("wallet_journal", sa.Column("recorded_at", _TS, nullable=True))
    op.execute("UPDATE wallet_journal SET recorded_at = occurred_at")
    op.alter_column(
        "wallet_journal",
        "recorded_at",
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    )
    op.add_column(
        "wallet_journal",
        sa.Column("time_basis", sa.String(), nullable=False, server_default=sa.text("'recorded'")),
    )
    op.create_check_constraint("ck_wallet_journal_time_basis", "wallet_journal", "time_basis IN ('chain', 'recorded')")

    op.create_table(
        "wallet_notice_settings",
        sa.Column("user_id", sa.String(), primary_key=True),
        sa.Column("email_mode", sa.Text(), nullable=False),
        sa.Column("updated_at", _TS, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.CheckConstraint("email_mode IN ('all', 'urgent', 'none')", name="ck_wallet_notice_settings_email_mode"),
    )

    op.create_index(
        "ix_wallet_purchases_reserved_id",
        "wallet_purchases",
        [sa.text("reserved_at DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_wallet_purchases_amount_id",
        "wallet_purchases",
        [sa.text("amount_atomic DESC"), sa.text("id DESC")],
    )
    op.create_index(
        "ix_wallet_journal_account_occurred",
        "wallet_journal",
        ["account", "occurred_at", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_wallet_journal_account_occurred", table_name="wallet_journal")
    op.drop_index("ix_wallet_purchases_amount_id", table_name="wallet_purchases")
    op.drop_index("ix_wallet_purchases_reserved_id", table_name="wallet_purchases")
    op.drop_table("wallet_notice_settings")
    op.drop_constraint("ck_wallet_journal_time_basis", "wallet_journal", type_="check")
    op.drop_column("wallet_journal", "time_basis")
    op.drop_column("wallet_journal", "recorded_at")
    for table, column, _type in reversed(_NULLABLE_COLUMNS):
        op.drop_column(table, column)
