"""table_registry.enforcement_mode

Revision ID: 0187_table_enforcement_mode
Revises: 0186_merge_source_access
Create Date: 2026-10-02
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0187_table_enforcement_mode"
down_revision: str | Sequence[str] | None = "0186_merge_source_access"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("table_registry", sa.Column("enforcement_mode", sa.String(), nullable=True))
    op.create_check_constraint(
        "ck_table_registry_enforcement_mode",
        "table_registry",
        "enforcement_mode IS NULL OR enforcement_mode IN ('service', 'passthrough')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_table_registry_enforcement_mode", "table_registry", type_="check")
    op.drop_column("table_registry", "enforcement_mode")
