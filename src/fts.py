"""DuckDB FTS extension helpers for knowledge-item BM25 search (issue #121).

The extension is per-connection: ``INSTALL fts`` is persisted at the engine
level, ``LOAD fts`` must run on every fresh DuckDB connection. The index
over ``knowledge_items`` is a *static snapshot* — DuckDB doesn't track
base-table INSERT / UPDATE / DELETE automatically.

We rebuild on demand inside ``search()`` (cheap at corpus sizes
< a few thousand rows; acceptance bound is sub-100ms) and fall back to
``ILIKE`` when the extension can't be loaded — offline installs and
sandboxed CI runners that block extension downloads must still serve
the search box, just without relevance ranking.

``strip_accents=1`` lets queries like ``cesky`` match documents
containing ``česky`` — the Czech-diacritics acceptance from #121.
"""

from __future__ import annotations

import logging

import duckdb

from src.sql_ident import quote_ident

logger = logging.getLogger(__name__)


def _drop_stale_fts_index(conn: duckdb.DuckDBPyConnection, table: str) -> None:
    """Drop the previous index's ``fts_main_<table>`` tables explicitly,
    before ``create_fts_index`` gets to drop them by cascade.

    This is what keeps ``system.duckdb.wal`` replayable (reported while
    working #2352; ``tests/test_fts_wal_replay.py``). ``create_fts_index(...,
    overwrite=1)`` disposes of the old index with ``DROP SCHEMA ... CASCADE``,
    and DuckDB (1.5.5) writes NO WAL drop entry for a cascaded dependent whose
    catalog entry was ALTERed in this process's lifetime — which the FTS
    builder does to its own ``docs`` / ``terms`` / ``dict`` tables while
    constructing the index. Replay does not cascade, so it reaches the schema
    drop with those tables still present and raises ``Cannot drop entry
    "fts_main_<table>" because there are entries that depend on it``. The WAL
    is then unreplayable, and ``src/db.py``'s salvage has no option but to
    discard it and reopen at the last checkpoint — silently rolling back every
    system-state write since (registered tables, users, PATs, grants).

    The arming sequence needs a CHECKPOINT between two ``create_fts_index``
    calls on one database instance, which production always has: both indexes
    are rebuilt at boot, ``checkpoint_system_db()`` runs every few minutes
    (#710), and DuckDB auto-checkpoints at 16 MB. An explicit ``DROP TABLE``
    *is* logged to the WAL, so dropping the tables ourselves leaves the
    subsequent cascade nothing ALTERed to trip over.

    Best-effort by design: on any DuckDB error we log and fall through to
    ``overwrite=1``, which is exactly the previous behaviour — never worse.
    """
    schema = f"fts_main_{table}"
    try:
        objects = conn.execute(
            "SELECT 'TABLE' AS kind, table_name AS name FROM duckdb_tables() WHERE schema_name = ? "
            "UNION ALL "
            "SELECT 'VIEW' AS kind, view_name AS name FROM duckdb_views() WHERE schema_name = ?",
            [schema, schema],
        ).fetchall()
        for kind, name in objects:
            # kind is our own literal; name comes from DuckDB's catalog.
            conn.execute(f"DROP {kind} IF EXISTS {quote_ident(schema)}.{quote_ident(name)}")
    except duckdb.Error as e:
        logger.debug(
            "Could not pre-drop the stale FTS index tables for %s (%s); falling back to create_fts_index(overwrite=1)",
            table,
            e,
        )


def ensure_fts_loaded(conn: duckdb.DuckDBPyConnection) -> bool:
    """``INSTALL`` + ``LOAD`` the DuckDB ``fts`` extension on ``conn``.

    Idempotent: re-running on a connection that already has the extension
    loaded is a no-op. Returns ``True`` on success, ``False`` on any
    DuckDB error (network-blocked install, sandboxed CI runner without
    extension repo access, etc.). Callers should fall back to ``ILIKE``
    on ``False``.
    """
    try:
        conn.execute("INSTALL fts")
        conn.execute("LOAD fts")
        return True
    except duckdb.Error as e:
        logger.warning(
            "DuckDB fts extension unavailable; knowledge search will fall back to ILIKE: %s",
            e,
        )
        return False


def ensure_knowledge_fts_index(conn: duckdb.DuckDBPyConnection) -> bool:
    """Create (or rebuild) the BM25 FTS index over ``knowledge_items``.

    The index covers ``title`` and ``content``, keyed by ``id``.
    ``overwrite=1`` makes the call idempotent: if the index already
    exists it's dropped and rebuilt from the current snapshot — which is
    how we keep it in sync with INSERT/UPDATE/DELETE without per-row
    update hooks (DuckDB FTS doesn't ship those).

    ``strip_accents=1`` + ``lower=1`` give us case- and diacritic-
    insensitive matching out of the box (``cesky`` → ``česky``).

    Returns ``True`` if the index is now usable, ``False`` if either
    the extension or the PRAGMA call failed. Falsy return is the signal
    for ``KnowledgeRepository.search`` to use the ILIKE path.
    """
    if not ensure_fts_loaded(conn):
        return False
    try:
        # Retire the previous index's tables with explicit DROPs first — what
        # makes the resulting WAL replayable. See _drop_stale_fts_index.
        _drop_stale_fts_index(conn, "knowledge_items")
        conn.execute(
            "PRAGMA create_fts_index("
            "'main.knowledge_items', 'id', 'title', 'content', "
            "strip_accents=1, lower=1, overwrite=1)"
        )
        # Shorten the window in which the fresh FTS DDL lives only in
        # ``system.duckdb.wal``: a kill before the next checkpoint means the
        # next process has to replay ~11 kB of index DDL it does not need.
        # This is no longer what protects replayability (_drop_stale_fts_index
        # is) — it stays best-effort: a read-only handle or a refusing DuckDB
        # can make CHECKPOINT raise and that must not break search.
        try:
            conn.execute("CHECKPOINT")
        except duckdb.Error as ckpt_err:
            logger.debug(
                "FTS index created but CHECKPOINT failed (%s); WAL flush deferred",
                ckpt_err,
            )
        return True
    except duckdb.Error as e:
        logger.warning(
            "Failed to (re)create FTS index on knowledge_items; falling back to ILIKE: %s",
            e,
        )
        return False


def ensure_glossary_fts_index(conn: duckdb.DuckDBPyConnection) -> bool:
    """Create (or rebuild) the BM25 FTS index over ``glossary_terms``.

    Mirrors ``ensure_knowledge_fts_index`` exactly — same idempotent
    ``overwrite=1`` rebuild-on-mutation strategy, same
    ``strip_accents=1, lower=1`` matching, same explicit pre-drop of the
    previous index (the WAL-replayability fix) plus trailing best-effort
    CHECKPOINT, same ``False``-return-means-ILIKE-fallback contract. The index
    covers ``term`` and ``definition``, keyed by ``id``.
    """
    if not ensure_fts_loaded(conn):
        return False
    try:
        _drop_stale_fts_index(conn, "glossary_terms")
        conn.execute(
            "PRAGMA create_fts_index("
            "'main.glossary_terms', 'id', 'term', 'definition', "
            "strip_accents=1, lower=1, overwrite=1)"
        )
        try:
            conn.execute("CHECKPOINT")
        except duckdb.Error as ckpt_err:
            logger.debug(
                "FTS index created but CHECKPOINT failed (%s); WAL flush deferred",
                ckpt_err,
            )
        return True
    except duckdb.Error as e:
        logger.warning(
            "Failed to (re)create FTS index on glossary_terms; falling back to ILIKE: %s",
            e,
        )
        return False
