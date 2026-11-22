from __future__ import annotations

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0630_corpus_files_name_trgm"
down_revision: str | None = "0629_notification_visibility"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger(__name__)

_LARGE_TABLE_ROW_THRESHOLD = 3_000_000
_INDEXES = (
    ("idx_corpus_files_filename_trgm", "LOWER(filename)"),
    ("idx_corpus_files_path_trgm", "LOWER(path)"),
)


def _trgm_available(bind: sa.engine.Connection) -> bool:
    try:
        with bind.begin_nested():
            bind.execute(sa.text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    except sa.exc.DBAPIError:
        pass
    return bool(
        bind.execute(
            sa.text("SELECT 1 FROM pg_opclass WHERE opcname = 'gin_trgm_ops' AND pg_opclass_is_visible(oid)")
        ).first()
    )


def _statement(name: str, expression: str, *, concurrently: bool) -> str:
    mode = "CONCURRENTLY " if concurrently else ""
    return f"CREATE INDEX {mode}IF NOT EXISTS {name} ON corpus_files USING gin (({expression}) gin_trgm_ops)"


def upgrade() -> None:
    bind = op.get_bind()
    if not _trgm_available(bind):
        logger.warning(
            "The pg_trgm extension is not available on this database; skipping the corpus_files filename "
            "indexes. Document-link resolution still works without them, but each lookup scans every file row. "
            "As a superuser run CREATE EXTENSION IF NOT EXISTS pg_trgm; then %s; and %s;",
            _statement(*_INDEXES[0], concurrently=True),
            _statement(*_INDEXES[1], concurrently=True),
        )
        return
    large = bool(
        bind.execute(
            sa.text("SELECT EXISTS (SELECT 1 FROM corpus_files OFFSET :n)"), {"n": _LARGE_TABLE_ROW_THRESHOLD}
        ).scalar()
    )
    if not large:
        for name, expression in _INDEXES:
            op.execute(sa.text(_statement(name, expression, concurrently=False)))
        return
    logger.warning(
        "corpus_files has over %d rows; skipping the filename trigram indexes during the startup migration. "
        "Document-link resolution still works without them, but each lookup scans every file row. Run once, "
        "off-peak: %s; %s; If a cancelled attempt left an index INVALID, run DROP INDEX CONCURRENTLY IF EXISTS "
        "<name>; first.",
        _LARGE_TABLE_ROW_THRESHOLD,
        _statement(*_INDEXES[0], concurrently=True),
        _statement(*_INDEXES[1], concurrently=True),
    )


def downgrade() -> None:
    for name, _expression in reversed(_INDEXES):
        op.execute(sa.text(f"DROP INDEX IF EXISTS {name}"))
