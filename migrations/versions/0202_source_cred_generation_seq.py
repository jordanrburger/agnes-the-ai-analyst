"""source_user_credentials.generation from a sequence, so a reconnect never reuses one

Revision ID: 0202_source_cred_generation_seq
Revises: 0201_bigquery_enforcement_epoch
Create Date: 2026-10-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0202_source_cred_generation_seq"
down_revision: str | Sequence[str] | None = "0201_bigquery_enforcement_epoch"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_SEQUENCE = "source_user_credentials_generation_seq"


def upgrade() -> None:
    op.execute(sa.schema.CreateSequence(sa.Sequence(_SEQUENCE), if_not_exists=True))
    op.execute(
        f"SELECT setval('{_SEQUENCE}', m) FROM (SELECT MAX(generation) AS m FROM source_user_credentials) AS s "
        "WHERE m IS NOT NULL"
    )
    op.execute(f"UPDATE source_user_credentials SET generation = nextval('{_SEQUENCE}')")
    op.alter_column(
        "source_user_credentials",
        "generation",
        server_default=sa.text(f"nextval('{_SEQUENCE}')"),
        existing_type=sa.Integer(),
        existing_nullable=False,
    )


def downgrade() -> None:
    op.alter_column(
        "source_user_credentials",
        "generation",
        server_default=sa.text("1"),
        existing_type=sa.Integer(),
        existing_nullable=False,
    )
    op.execute(sa.schema.DropSequence(sa.Sequence(_SEQUENCE), if_exists=True))
