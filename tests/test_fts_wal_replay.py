"""An FTS index rebuild must not leave a WAL that DuckDB cannot replay.

Reported while working #2352, from a real instance's boot log::

    WARNING ... WAL replay failed (Dependency Error: Failure while replaying
    WAL file ".../system.duckdb.wal": Cannot drop entry
    "fts_main_glossary_terms" because there are entries that depend on it.)
    — discarded the unreplayable WAL and reopened system.duckdb at its last
    checkpoint. Transactions written since that checkpoint are lost ...

The discard-and-reopen salvage in ``src/db.py`` is working as designed — it
is the deliberate safety net for a corrupt WAL. The defect is upstream: the
WAL should never have become unreplayable. ``PRAGMA create_fts_index(...,
overwrite=1)`` drops the previous ``fts_main_<table>`` schema with
``DROP SCHEMA ... CASCADE``, and DuckDB (1.5.5) does not write a WAL drop
entry for a cascaded dependent whose catalog entry was ALTERed in this
process's lifetime — which the FTS builder does to ``docs`` / ``terms`` /
``dict`` while constructing the index. Replay therefore reaches the schema
drop with those three tables still present and refuses it (replay does not
cascade).

The exact arming sequence, all three within one process lifetime:

1. ``create_fts_index`` builds the index (ALTERing its own tables),
2. **any** CHECKPOINT — the trailing one in ``src/fts.py``, the periodic
   ``checkpoint_system_db()`` loop (#710), DuckDB's 16 MB auto-checkpoint,
   or a CHECKPOINT on any other cursor of the same database,
3. ``create_fts_index`` runs again (boot rebuild → glossary/knowledge write).

Step 3's ``DROP SCHEMA ... CASCADE`` is then a live landmine in the WAL until
the next successful checkpoint clears it. In production step 2 is guaranteed:
the app rebuilds both indexes at boot and checkpoints every few minutes.

These tests use ``PRAGMA disable_checkpoint_on_shutdown`` +
``SET wal_autocheckpoint='1TB'`` and close the handle — which is exactly the
on-disk state a SIGKILL leaves (a populated WAL for the next process to
replay), deterministically and without a real kill.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pytest

# The raw PRAGMA pair, spelled out here rather than imported, so these tests
# pin DuckDB's behaviour for the *sequence* independently of what src/fts.py
# currently emits.
_RAW_CREATE = {
    "glossary": (
        "PRAGMA create_fts_index('main.glossary_terms', 'id', 'term', 'definition', "
        "strip_accents=1, lower=1, overwrite=1)"
    ),
    "knowledge": (
        "PRAGMA create_fts_index('main.knowledge_items', 'id', 'title', 'content', "
        "strip_accents=1, lower=1, overwrite=1)"
    ),
}
_FTS_SCHEMA = {
    "glossary": "fts_main_glossary_terms",
    "knowledge": "fts_main_knowledge_items",
}


class _KilledBeforeCheckpointConn:
    """Real connection, but ``CHECKPOINT`` raises.

    Stands in for the two ways the trailing best-effort CHECKPOINT in
    ``src/fts.py`` fails to cover the DDL it follows: the process is killed
    in the window between them (OOM, short deploy grace), or DuckDB refuses
    the CHECKPOINT itself — which ``src/fts.py`` documents as possible and
    swallows at debug level. Either way the FTS DDL stays in the WAL.
    """

    def __init__(self, real):
        self._real = real
        self.calls: list[str] = []

    def execute(self, sql, *args, **kwargs):
        self.calls.append(sql)
        if sql.strip().upper() == "CHECKPOINT":
            raise duckdb.Error("Cannot CHECKPOINT: there are other transactions active")
        return self._real.execute(sql, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._real, name)


@pytest.fixture(autouse=True)
def _reset_system_db_singleton():
    """Never leave ``src.db``'s cached connection pointing at this test's
    tmp_path — these tests deliberately open and abandon it."""
    yield
    import src.db as db_mod

    if db_mod._system_db_conn is not None:
        try:
            db_mod._system_db_conn.close()
        except Exception:
            pass
    db_mod._system_db_conn = None
    db_mod._system_db_path = None


def _fresh_system_db(tmp_path, monkeypatch):
    """Open a real system.duckdb under a private DATA_DIR, configured so the
    process's exit leaves a dirty WAL like a SIGKILL would."""
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    import src.db as db_mod

    db_mod._system_db_conn = None
    db_mod._system_db_path = None
    conn = db_mod.get_system_db()
    # No graceful checkpoint on close, and never the 16 MB auto-checkpoint:
    # every write from here on stays in the WAL until we checkpoint by hand.
    conn.execute("PRAGMA disable_checkpoint_on_shutdown")
    conn.execute("SET wal_autocheckpoint='1TB'")
    return db_mod, conn


def _simulate_kill(db_mod) -> None:
    """Drop the process's handle WITHOUT ``close_system_db()``'s graceful
    CHECKPOINT — i.e. what SIGKILL leaves on disk."""
    db_mod._system_db_conn.close()
    db_mod._system_db_conn = None
    db_mod._system_db_path = None


def _seed_indexed_row(conn, kind: str, suffix: str = "1") -> None:
    if kind == "glossary":
        conn.execute(
            "INSERT INTO glossary_terms (id, term, definition) VALUES (?, ?, ?)",
            [f"g{suffix}", f"term {suffix}", "a definition of the term"],
        )
    else:
        conn.execute(
            "INSERT INTO knowledge_items (id, title, content, category) VALUES (?, ?, ?, ?)",
            [f"k{suffix}", f"title {suffix}", "the content of the item", "general"],
        )


def _register_connection(conn, source_id: str) -> None:
    """The admin state whose loss was reported: a data-source connection
    registered through the admin UI shortly before the restart."""
    conn.execute(
        "INSERT INTO table_registry (id, name, source_type, query_mode) VALUES (?, ?, ?, ?)",
        [source_id, source_id, "local", "local"],
    )


def _registry_count(conn, source_id: str) -> int:
    return conn.execute("SELECT count(*) FROM table_registry WHERE id = ?", [source_id]).fetchone()[0]


def _fts_available(conn) -> bool:
    from src.fts import ensure_fts_loaded

    return ensure_fts_loaded(conn)


# ---------------------------------------------------------------------------
# 1. The defect, on the shipped code path.
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["glossary", "knowledge"])
def test_fts_rebuild_leaves_a_replayable_wal(kind, tmp_path, monkeypatch):
    """Production shape: boot builds the index and checkpoints; a later write
    to the indexed table rebuilds it; the process dies before that rebuild's
    trailing checkpoint. The next process must be able to replay the WAL —
    and the admin row written since the last checkpoint must survive."""
    from src.fts import ensure_glossary_fts_index, ensure_knowledge_fts_index

    db_mod, conn = _fresh_system_db(tmp_path, monkeypatch)
    if not _fts_available(conn):
        pytest.skip("fts extension not loadable in this environment")
    ensure_index = ensure_glossary_fts_index if kind == "glossary" else ensure_knowledge_fts_index
    db_path = Path(tmp_path) / "state" / "system.duckdb"

    # Boot-time rebuild (app/main.py lifespan). Its trailing CHECKPOINT
    # succeeds — and is the checkpoint that arms the next rebuild's drop.
    _seed_indexed_row(conn, kind, "1")
    assert ensure_index(conn) is True

    # Admin state written after that last successful checkpoint.
    _register_connection(conn, "orders_v2")

    # A write to the indexed table rebuilds the index; the process is killed
    # in the window between that DDL and its trailing CHECKPOINT.
    _seed_indexed_row(conn, kind, "2")
    assert ensure_index(_KilledBeforeCheckpointConn(conn)) is True
    _simulate_kill(db_mod)

    wal = Path(str(db_path) + ".wal")
    assert wal.exists() and wal.stat().st_size > 0, (
        "test premise: the simulated kill must leave a populated WAL for the next process to replay"
    )

    # The next process opens the file. A plain open is what DuckDB itself
    # does — no Agnes recovery net involved — so this is the replay assertion.
    replayed = duckdb.connect(str(db_path))
    try:
        assert _registry_count(replayed, "orders_v2") == 1
    finally:
        replayed.close()

    # And through the real opener, whose WAL salvage would have silently
    # discarded that row.
    db_mod._system_db_conn = None
    db_mod._system_db_path = None
    reopened = db_mod.get_system_db()
    assert _registry_count(reopened, "orders_v2") == 1, "admin state written since the last checkpoint was lost"
    assert not list(Path(tmp_path, "state").glob("system.duckdb.wal.discarded.*")), (
        "the WAL salvage fired, which means the WAL was unreplayable"
    )


@pytest.mark.parametrize("kind", ["glossary", "knowledge"])
def test_fts_rebuild_drops_index_tables_before_recreating(kind, tmp_path, monkeypatch):
    """Structural guard for the fix: the previous index's tables are dropped
    by explicit ``DROP TABLE`` (each of which DuckDB *does* log to the WAL)
    before ``create_fts_index`` runs, so its own ``DROP SCHEMA ... CASCADE``
    never has an ALTERed dependent to cascade over. The trailing CHECKPOINT
    still comes last."""
    from src.fts import ensure_glossary_fts_index, ensure_knowledge_fts_index

    db_mod, conn = _fresh_system_db(tmp_path, monkeypatch)
    if not _fts_available(conn):
        pytest.skip("fts extension not loadable in this environment")
    ensure_index = ensure_glossary_fts_index if kind == "glossary" else ensure_knowledge_fts_index

    _seed_indexed_row(conn, kind, "1")
    assert ensure_index(conn) is True  # first build: nothing to drop

    rec = _KilledBeforeCheckpointConn(conn)
    assert ensure_index(rec) is True  # rebuild: the previous index must go first

    schema = _FTS_SCHEMA[kind]
    drops = [i for i, c in enumerate(rec.calls) if c.upper().startswith("DROP TABLE") and schema in c]
    create_i = next(i for i, c in enumerate(rec.calls) if "create_fts_index" in c)
    assert drops, f"no explicit DROP TABLE for the {schema} index tables: {rec.calls}"
    assert max(drops) < create_i, f"index tables must be dropped BEFORE the rebuild: {rec.calls}"
    ckpt_i = next(i for i, c in enumerate(rec.calls) if c.strip().upper() == "CHECKPOINT")
    assert ckpt_i > create_i, "CHECKPOINT must still trail the DDL"

    _simulate_kill(db_mod)


# ---------------------------------------------------------------------------
# 2. Why it matters: what an unreplayable WAL costs.
# ---------------------------------------------------------------------------


def test_unreplayable_wal_costs_the_admin_state_written_since_the_checkpoint(tmp_path, monkeypatch):
    """The consequence, driven by the raw ``overwrite=1`` sequence (NOT by
    ``src/fts.py``, which must never emit it again).

    Proves both halves of the reported failure: DuckDB refuses to replay the
    WAL with the verbatim ``Cannot drop entry "fts_main_glossary_terms"``
    dependency error, and the salvage path then reopens at the last
    checkpoint — so the data-source connection registered after it is gone.
    """
    import src.db as db_mod_import

    db_mod, conn = _fresh_system_db(tmp_path, monkeypatch)
    if not _fts_available(conn):
        pytest.skip("fts extension not loadable in this environment")
    db_path = Path(tmp_path) / "state" / "system.duckdb"

    _seed_indexed_row(conn, "glossary", "1")
    conn.execute(_RAW_CREATE["glossary"])
    conn.execute("CHECKPOINT")  # the arming checkpoint

    _register_connection(conn, "orders_v2")  # admin state, post-checkpoint
    _seed_indexed_row(conn, "glossary", "2")
    conn.execute(_RAW_CREATE["glossary"])  # DROP SCHEMA CASCADE over ALTERed tables
    _simulate_kill(db_mod)

    try:
        probe = duckdb.connect(str(db_path))
    except duckdb.Error as e:
        replay_error = str(e)
    else:
        probe.close()
        pytest.skip(
            "this DuckDB build replays the raw create_fts_index(overwrite=1) "
            "rebuild cleanly; the guard in src/fts.py is belt-and-braces here"
        )

    assert 'Cannot drop entry "fts_main_glossary_terms"' in replay_error, replay_error
    assert "Failure while replaying WAL" in replay_error, replay_error

    # The salvage net: opens, tells the truth in the log, and loses the rows
    # written since the checkpoint.
    recovered = db_mod_import._try_open_system_db(str(db_path))
    try:
        assert _registry_count(recovered, "orders_v2") == 0, (
            "premise of the whole fix: the WAL discard rolls back post-checkpoint admin state"
        )
    finally:
        recovered.close()
    assert list(Path(tmp_path, "state").glob("system.duckdb.wal.discarded.*")), (
        "the unreplayable WAL should have been preserved aside for forensics"
    )
