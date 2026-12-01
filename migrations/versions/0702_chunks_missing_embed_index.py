"""corpus_chunks_missing_embedding_index

Revision ID: 0702_chunks_missing_embed_index
Revises: 0700_clear_false_outside_marks, 0701_app_menu_sections
Create Date: 2026-12-01
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0702_chunks_missing_embed_index"
down_revision: str | Sequence[str] | None = ("0700_clear_false_outside_marks", "0701_app_menu_sections")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

INDEX_NAME = "idx_corpus_chunks_missing_embedding"

_LARGE_TABLE_ROW_THRESHOLD = 1_000_000

_CONCURRENT_BUILD_SQL = (
    f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {INDEX_NAME} ON corpus_chunks (id) WHERE embedding IS NULL;"
)


def deferred_indexes(bind: sa.Connection) -> set[str]:
    large = bind.execute(
        sa.text("SELECT EXISTS (SELECT 1 FROM corpus_chunks OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD}
    ).scalar()
    return {INDEX_NAME} if large else set()


def upgrade() -> None:
    if op.get_context().as_sql or INDEX_NAME not in deferred_indexes(op.get_bind()):
        op.create_index(
            INDEX_NAME,
            "corpus_chunks",
            ["id"],
            postgresql_where=sa.text("embedding IS NULL"),
            if_not_exists=True,
        )
        return
    logger.warning(
        "corpus_chunks has over %d rows; skipping the index %s during the startup migration to avoid holding a "
        "share lock on a table under active write load. The embedding backfill still works without it, but every "
        "run walks the already embedded chunks first and can hit its statement timeout. Run this once, off-peak: "
        "%s If a cancelled attempt left the index INVALID, run DROP INDEX CONCURRENTLY IF EXISTS %s; first.",
        _LARGE_TABLE_ROW_THRESHOLD,
        INDEX_NAME,
        _CONCURRENT_BUILD_SQL,
        INDEX_NAME,
    )


def downgrade() -> None:
    op.drop_index(INDEX_NAME, table_name="corpus_chunks", if_exists=True)
