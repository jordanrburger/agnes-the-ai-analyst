"""Two orchestrator rebuilds running concurrently must serialize.

Mirrors ``tests/db_pg/test_seed_lease_contract.py`` — uses the repo's
existing PG test fixture (``pg_engine`` from ``tests/db_pg/conftest.py``).
"""

import threading

import sqlalchemy as sa

from src.db_pg import rebuild_lease
from tests._wait import wait_until


def _waiters_on(engine, key: int) -> int:
    with engine.connect() as conn:
        return conn.execute(
            sa.text(
                "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted "
                "AND ((classid::bigint << 32) | objid::bigint) = :key"
            ),
            {"key": key},
        ).scalar_one()


def test_rebuild_lease_serializes(pg_engine, monkeypatch):
    # Point src.db_pg's process-wide singleton at the fixture's pgserver
    # instance (same pattern the ``state_backend`` fixture in conftest.py
    # uses) and force the PG lease path regardless of the ambient backend.
    import src.db_pg as db_pg

    monkeypatch.setenv("DATABASE_URL", str(pg_engine.url))
    monkeypatch.setattr(db_pg, "_lease_use_pg", lambda: True)
    db_pg.dispose()

    order: list[str] = []
    held = threading.Event()

    def hold():
        with rebuild_lease():
            order.append("first-in")
            held.set()
            wait_until(lambda: _waiters_on(pg_engine, db_pg._REBUILD_LEASE_ID) == 1, timeout=10)
            order.append("first-out")

    def contend():
        assert held.wait(10)
        with rebuild_lease():
            order.append("second-in")

    try:
        t1, t2 = threading.Thread(target=hold), threading.Thread(target=contend)
        t1.start()
        t2.start()
        t1.join(30)
        t2.join(30)
    finally:
        db_pg.dispose()

    assert order == ["first-in", "first-out", "second-in"]


def test_rebuild_lease_noop_on_duckdb(monkeypatch):
    def no_engine():
        raise AssertionError("the DuckDB lease reached Postgres")

    monkeypatch.setattr("src.db_pg._lease_use_pg", lambda: False)
    monkeypatch.setattr("src.db_pg.get_engine", no_engine)
    entered: list[str] = []
    with rebuild_lease():
        entered.append("in")
    assert entered == ["in"]
