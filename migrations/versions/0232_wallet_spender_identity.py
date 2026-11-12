"""Wallet: separate the spender, the payer and the manager of a purchase

Revision ID: 0232_wallet_spender_identity
Revises: 0231_drop_legacy_memory_items
Create Date: 2026-10-09
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0232_wallet_spender_identity"
down_revision: str | Sequence[str] | None = "0231_drop_legacy_memory_items"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("wallet_purchases", sa.Column("spent_by_user_id", sa.String(), nullable=True))
    op.execute(sa.text("UPDATE wallet_purchases SET spent_by_user_id = funding_user_id"))
    op.alter_column("wallet_purchases", "spent_by_user_id", nullable=False)
    op.drop_constraint("uq_wallet_purchases_idempotency", "wallet_purchases", type_="unique")
    op.create_unique_constraint(
        "uq_wallet_purchases_idempotency", "wallet_purchases", ["spent_by_user_id", "idempotency_key"]
    )

    op.drop_index("ix_purchased_access_owner", table_name="purchased_access")
    op.drop_index("ix_purchased_access_funder", table_name="purchased_access")
    op.alter_column("purchased_access", "funding_user_id", new_column_name="manager_user_id")
    op.create_index("ix_purchased_access_owner", "purchased_access", ["buying_agent_id", "manager_user_id"])
    op.create_index("ix_purchased_access_funder", "purchased_access", ["manager_user_id", "status"])

    op.drop_constraint("uq_access_credentials_idempotency", "access_credentials", type_="unique")
    op.alter_column("access_credentials", "funding_user_id", new_column_name="payer_user_id")
    op.add_column("access_credentials", sa.Column("spent_by_user_id", sa.String(), nullable=True))
    op.add_column("access_credentials", sa.Column("mandate_id", sa.String(), nullable=True))
    op.execute(sa.text("UPDATE access_credentials SET spent_by_user_id = payer_user_id"))
    op.execute(
        sa.text(
            "UPDATE access_credentials c SET mandate_id = p.mandate_id FROM wallet_purchases p"
            " WHERE p.access_credential_id = c.id"
        )
    )
    op.alter_column("access_credentials", "spent_by_user_id", nullable=False)
    op.create_unique_constraint(
        "uq_access_credentials_idempotency", "access_credentials", ["spent_by_user_id", "idempotency_key"]
    )
    op.create_index("ix_access_credentials_payer", "access_credentials", ["payer_user_id"])


def downgrade() -> None:
    divergent = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT (SELECT count(*) FROM wallet_purchases WHERE spent_by_user_id <> funding_user_id)"
                " + (SELECT count(*) FROM access_credentials WHERE spent_by_user_id <> payer_user_id)"
            )
        )
        .scalar()
    )
    if divergent:
        raise RuntimeError("cannot downgrade: rows exist where the spender differs from the payer")

    op.drop_index("ix_access_credentials_payer", table_name="access_credentials")
    op.drop_constraint("uq_access_credentials_idempotency", "access_credentials", type_="unique")
    op.drop_column("access_credentials", "mandate_id")
    op.drop_column("access_credentials", "spent_by_user_id")
    op.alter_column("access_credentials", "payer_user_id", new_column_name="funding_user_id")
    op.create_unique_constraint(
        "uq_access_credentials_idempotency", "access_credentials", ["funding_user_id", "idempotency_key"]
    )

    op.drop_index("ix_purchased_access_funder", table_name="purchased_access")
    op.drop_index("ix_purchased_access_owner", table_name="purchased_access")
    op.alter_column("purchased_access", "manager_user_id", new_column_name="funding_user_id")
    op.create_index("ix_purchased_access_owner", "purchased_access", ["buying_agent_id", "funding_user_id"])
    op.create_index("ix_purchased_access_funder", "purchased_access", ["funding_user_id", "status"])

    op.drop_constraint("uq_wallet_purchases_idempotency", "wallet_purchases", type_="unique")
    op.drop_column("wallet_purchases", "spent_by_user_id")
    op.create_unique_constraint(
        "uq_wallet_purchases_idempotency", "wallet_purchases", ["funding_user_id", "idempotency_key"]
    )
