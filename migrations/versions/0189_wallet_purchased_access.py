from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0189_wallet_purchased_access"
down_revision: str | None = "0188_artifact_ds_ref_contract"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _ts(name: str) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(timezone=True),
        server_default=sa.text("CURRENT_TIMESTAMP"),
        nullable=False,
    )


def _opt_ts(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=True)


def upgrade() -> None:
    op.add_column(
        "wallet_purchases",
        sa.Column("kind", sa.String(), server_default=sa.text("'fetch'"), nullable=False),
    )
    op.add_column("wallet_purchases", sa.Column("access_credential_id", sa.String(), nullable=True))
    op.add_column("wallet_purchases", sa.Column("response_size", sa.BigInteger(), nullable=True))
    op.create_check_constraint("ck_wallet_purchases_kind", "wallet_purchases", "kind IN ('fetch', 'access')")
    op.create_check_constraint(
        "ck_wallet_purchases_access_link",
        "wallet_purchases",
        "(kind = 'access') = (access_credential_id IS NOT NULL)",
    )
    op.create_unique_constraint("uq_wallet_purchases_access_credential", "wallet_purchases", ["access_credential_id"])

    op.create_table(
        "purchased_access",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("adapter", sa.String(), nullable=False),
        sa.Column("buying_agent_id", sa.String(), nullable=False),
        sa.Column("funding_user_id", sa.String(), nullable=False),
        sa.Column("mcp_source_id", sa.String(), nullable=False),
        sa.Column("projection_enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'provisioning'"), nullable=False),
        sa.Column("share_everyone", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("sharing_locked_by", sa.String(), nullable=True),
        _opt_ts("sharing_locked_at"),
        sa.Column("revoked_by", sa.String(), nullable=True),
        _opt_ts("revoked_at"),
        sa.Column("revoked_reason", sa.Text(), nullable=True),
        _opt_ts("expires_at"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('provisioning', 'active', 'provisioning_failed', 'failed', 'expired', 'revoked')",
            name="ck_purchased_access_status",
        ),
        sa.UniqueConstraint("mcp_source_id", name="uq_purchased_access_mcp_source"),
    )
    op.create_index("ix_purchased_access_owner", "purchased_access", ["buying_agent_id", "funding_user_id"])
    op.create_index("ix_purchased_access_funder", "purchased_access", ["funding_user_id", "status"])
    op.create_index("ix_purchased_access_status_expires", "purchased_access", ["status", "expires_at"])

    op.create_table(
        "purchased_access_groups",
        sa.Column("access_id", sa.String(), nullable=False),
        sa.Column("group_id", sa.String(), nullable=False),
        sa.Column("added_by", sa.String(), nullable=False),
        _ts("added_at"),
        sa.PrimaryKeyConstraint("access_id", "group_id", name="pk_purchased_access_groups"),
    )
    op.create_index("ix_purchased_access_groups_group", "purchased_access_groups", ["group_id"])

    op.create_table(
        "access_credentials",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("access_id", sa.String(), nullable=False),
        sa.Column("generation", sa.Integer(), nullable=False),
        sa.Column("funding_user_id", sa.String(), nullable=False),
        sa.Column("idempotency_key", sa.String(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("amount_atomic", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(), server_default=sa.text("'pending'"), nullable=False),
        sa.Column("operation_token", sa.String(), nullable=False),
        sa.Column("operation_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("failure_reason", sa.String(), nullable=True),
        _opt_ts("expires_at"),
        sa.Column("cleanup_after", sa.DateTime(timezone=True), nullable=False),
        _opt_ts("activated_at"),
        sa.Column("balance_atomic", sa.BigInteger(), nullable=True),
        sa.Column("balance_status", sa.String(), nullable=True),
        _opt_ts("balance_observed_at"),
        sa.Column("recovery_status", sa.Integer(), nullable=True),
        _opt_ts("recovery_expires_at"),
        sa.Column("credential_stored", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("projection_done", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        _opt_ts("scrub_until"),
        _opt_ts("credential_cleaned_at"),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'superseded', 'failed')", name="ck_access_credentials_status"
        ),
        sa.CheckConstraint(
            "failure_reason IS NULL OR failure_reason IN ('abandoned', 'purchase_refused', 'purchase_released',"
            " 'delivery_unrecoverable', 'extraction_failed', 'validation_failed', 'operation_lost')",
            name="ck_access_credentials_failure_reason",
        ),
        sa.CheckConstraint(
            "balance_status IS NULL OR balance_status IN ('ok', 'unknown')",
            name="ck_access_credentials_balance_status",
        ),
        sa.CheckConstraint("generation >= 1", name="ck_access_credentials_generation"),
        sa.CheckConstraint("amount_atomic > 0", name="ck_access_credentials_amount"),
        sa.UniqueConstraint("access_id", "generation", name="uq_access_credentials_generation"),
        sa.UniqueConstraint("funding_user_id", "idempotency_key", name="uq_access_credentials_idempotency"),
    )
    op.create_index(
        "uq_access_credentials_one_active",
        "access_credentials",
        ["access_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "uq_access_credentials_one_pending",
        "access_credentials",
        ["access_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index("ix_access_credentials_status_lease", "access_credentials", ["status", "operation_expires_at"])
    op.create_index("ix_access_credentials_cleanup", "access_credentials", ["cleanup_after"])
    op.create_index(
        "ix_access_credentials_recovery_expiry",
        "access_credentials",
        ["recovery_expires_at"],
        postgresql_where=sa.text("recovery_status IS NOT NULL"),
    )

    op.create_table(
        "access_usage",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("access_id", sa.String(), nullable=False),
        sa.Column("credential_id", sa.String(), nullable=True),
        sa.Column("purchase_id", sa.String(), nullable=True),
        sa.Column("mcp_source_id", sa.String(), nullable=True),
        sa.Column("tool", sa.String(), nullable=False),
        sa.Column("caller_user_id", sa.String(), nullable=True),
        sa.Column("agent_id", sa.String(), nullable=True),
        sa.Column("funding_user_id", sa.String(), nullable=True),
        sa.Column("session_id", sa.String(), nullable=True),
        sa.Column("turn_id", sa.String(), nullable=True),
        sa.Column("credential_kind", sa.String(), nullable=False),
        sa.Column("reported_transport", sa.String(), nullable=True),
        sa.Column(
            "authorization_basis",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column("state", sa.String(), server_default=sa.text("'started'"), nullable=False),
        sa.Column("outcome", sa.String(), nullable=True),
        sa.Column("error_code", sa.String(), nullable=True),
        _ts("started_at"),
        _opt_ts("finished_at"),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        _ts("created_at"),
        _ts("updated_at"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "credential_kind IN ('person_session', 'person_pat', 'agent_session', 'agent_pat',"
            " 'mcp_bridge', 'admin_test')",
            name="ck_access_usage_credential_kind",
        ),
        sa.CheckConstraint("state IN ('started', 'finished')", name="ck_access_usage_state"),
        sa.CheckConstraint(
            "outcome IS NULL OR outcome IN ('ok', 'denied', 'upstream_error', 'timeout', 'cancelled', 'unknown')",
            name="ck_access_usage_outcome",
        ),
    )
    op.create_index("ix_access_usage_access_started", "access_usage", ["access_id", "started_at"])
    op.create_index("ix_access_usage_state_started", "access_usage", ["state", "started_at"])
    op.create_index("ix_access_usage_caller_started", "access_usage", ["caller_user_id", "started_at"])
    op.create_index("ix_access_usage_agent_started", "access_usage", ["agent_id", "started_at"])


def downgrade() -> None:
    op.drop_index("ix_access_usage_agent_started", table_name="access_usage")
    op.drop_index("ix_access_usage_caller_started", table_name="access_usage")
    op.drop_index("ix_access_usage_state_started", table_name="access_usage")
    op.drop_index("ix_access_usage_access_started", table_name="access_usage")
    op.drop_table("access_usage")
    op.drop_index("ix_access_credentials_recovery_expiry", table_name="access_credentials")
    op.drop_index("ix_access_credentials_cleanup", table_name="access_credentials")
    op.drop_index("ix_access_credentials_status_lease", table_name="access_credentials")
    op.drop_index("uq_access_credentials_one_pending", table_name="access_credentials")
    op.drop_index("uq_access_credentials_one_active", table_name="access_credentials")
    op.drop_table("access_credentials")
    op.drop_index("ix_purchased_access_groups_group", table_name="purchased_access_groups")
    op.drop_table("purchased_access_groups")
    op.drop_index("ix_purchased_access_status_expires", table_name="purchased_access")
    op.drop_index("ix_purchased_access_funder", table_name="purchased_access")
    op.drop_index("ix_purchased_access_owner", table_name="purchased_access")
    op.drop_table("purchased_access")
    op.drop_constraint("uq_wallet_purchases_access_credential", "wallet_purchases", type_="unique")
    op.drop_constraint("ck_wallet_purchases_access_link", "wallet_purchases", type_="check")
    op.drop_constraint("ck_wallet_purchases_kind", "wallet_purchases", type_="check")
    op.drop_column("wallet_purchases", "response_size")
    op.drop_column("wallet_purchases", "access_credential_id")
    op.drop_column("wallet_purchases", "kind")
