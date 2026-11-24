"""claims_file_corpus_index

Revision ID: 0646_claims_file_corpus_index
Revises: 0645_session_facets_brain_use
Create Date: 2026-11-24
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0646_claims_file_corpus_index"
down_revision: str | Sequence[str] | None = "0645_session_facets_brain_use"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "idx_claims_file_corpus"

_LARGE_TABLE_ROW_THRESHOLD = 1_000_000

_CONCURRENT_BUILD_SQL = f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON claims (corpus_file_id, corpus_id);"


def upgrade() -> None:
    bind = op.get_bind()
    row_count = bind.execute(sa.text("SELECT COUNT(*) FROM claims")).scalar() or 0
    if row_count <= _LARGE_TABLE_ROW_THRESHOLD:
        op.create_index(INDEX_NAME, "claims", ["corpus_file_id", "corpus_id"], if_not_exists=True)
    else:
        logger.warning(
            "claims has %d rows (over the %d in-place-build threshold) — "
            "skipping the (corpus_file_id, corpus_id) index build during startup migration "
            "to avoid holding a share lock on a table under active write load. Graph search "
            "still works without it, just slower in SharePoint mode. Run this out-of-band, "
            "once, off-peak: %s",
            row_count,
            _LARGE_TABLE_ROW_THRESHOLD,
            _CONCURRENT_BUILD_SQL,
        )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="claims", if_exists=True)
