"""claims uniqueness includes the audience variant

Revision ID: 0200_claims_audience_unique
Revises: 0199_memory_signals
Create Date: 2026-10-05
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0200_claims_audience_unique"
down_revision: str | None = "0199_memory_signals"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_index("uq_claims_subject_file_quote", table_name="claims")
    op.create_index(
        "uq_claims_subject_file_quote",
        "claims",
        [
            sa.text("COALESCE(fact_id, edge_id)"),
            sa.text("corpus_file_id"),
            sa.text("quote_hash"),
            sa.text("COALESCE(audience, '')"),
        ],
        unique=True,
    )


def downgrade() -> None:
    op.execute(
        "DELETE FROM claims WHERE id IN ("
        "SELECT id FROM ("
        "SELECT id, ROW_NUMBER() OVER ("
        "PARTITION BY COALESCE(fact_id, edge_id), corpus_file_id, quote_hash "
        "ORDER BY (audience IS NULL), audience, id) AS rn FROM claims"
        ") ranked WHERE rn > 1)"
    )
    op.drop_index("uq_claims_subject_file_quote", table_name="claims")
    op.create_index(
        "uq_claims_subject_file_quote",
        "claims",
        [sa.text("COALESCE(fact_id, edge_id)"), sa.text("corpus_file_id"), sa.text("quote_hash")],
        unique=True,
    )
