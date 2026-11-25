"""claims_file_corpus_index

Revision ID: 0657_claims_file_corpus_index
Revises: 0656_fast_path_decisions
Create Date: 2026-11-24
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import context, op

revision: str = "0657_claims_file_corpus_index"
down_revision: str | Sequence[str] | None = "0656_fast_path_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "idx_claims_file_corpus"

_LARGE_TABLE_ROW_THRESHOLD = 1_000_000

_CONCURRENT_BUILD_SQL = f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON claims (corpus_file_id, corpus_id);"


def deferred_indexes(bind: sa.Connection) -> set[str]:
    if context.is_offline_mode():
        return set()
    large = bind.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM claims OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD}
    ).scalar()
    return {INDEX_NAME} if large else set()


def upgrade() -> None:
    if INDEX_NAME not in deferred_indexes(op.get_bind()):
        op.create_index(INDEX_NAME, "claims", ["corpus_file_id", "corpus_id"], if_not_exists=True)
        return
    logger.warning(
        "claims has over %d rows; skipping the index %s during the startup migration to avoid holding a share "
        "lock on a table under active write load. Graph search still works without it, just slower in "
        "SharePoint mode. Run this once, off-peak: %s If a cancelled attempt left the index INVALID, run "
        "DROP INDEX CONCURRENTLY IF EXISTS %s; first.",
        _LARGE_TABLE_ROW_THRESHOLD,
        INDEX_NAME,
        _CONCURRENT_BUILD_SQL,
        INDEX_NAME,
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="claims", if_exists=True)
