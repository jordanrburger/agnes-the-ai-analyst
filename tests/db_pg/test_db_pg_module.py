"""Tests for src/db_pg.py — engine/session factory + DeclarativeBase.

Mirrors the shape of src/db.py::get_system_db (lines 937-959): a process-
wide singleton engine guarded by a lock, lazy-initialized, reads the URL
from AGNES_DB_URL / DATABASE_URL. Disposing the engine is supported for
test isolation.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session


def test_get_engine_returns_singleton(_pg_url, monkeypatch):
    """get_engine() returns the same Engine across calls.

    Matches the DuckDB singleton pattern in src/db.py (one process owns
    one connection pool, all repos share it).
    """
    import src.db_pg as db_pg

    db_pg.dispose()
    monkeypatch.setenv("AGNES_DB_URL", _pg_url)
    e1 = db_pg.get_engine()
    e2 = db_pg.get_engine()
    assert e1 is e2


def test_get_engine_reads_url_from_env(_pg_url, monkeypatch, tmp_path):
    """No URL → RuntimeError. With AGNES_DB_URL set → connects."""
    import src.db_pg as db_pg

    db_pg.dispose()
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    # Also ensure no instance.yaml overlay leaks in from another test's
    # DATA_DIR — point at a guaranteed-missing path.
    monkeypatch.setattr("src.db_state_machine._OVERLAY_PATH", tmp_path / "missing.yaml")
    with pytest.raises(RuntimeError, match="Postgres URL is unset"):
        db_pg.get_engine()

    monkeypatch.setenv("AGNES_DB_URL", _pg_url)
    db_pg.dispose()
    eng = db_pg.get_engine()
    with eng.connect() as conn:
        assert conn.execute(sa.text("SELECT 42")).scalar() == 42


def test_get_session_yields_session(_pg_url, monkeypatch):
    """get_session() is a context-manager that produces a Session."""
    import src.db_pg as db_pg

    db_pg.dispose()
    monkeypatch.setenv("AGNES_DB_URL", _pg_url)
    with db_pg.get_session() as session:
        assert isinstance(session, Session)
        assert session.execute(sa.text("SELECT 7")).scalar() == 7


def test_dispose_clears_singleton(_pg_url, monkeypatch):
    """Calling dispose() drops the engine; next get_engine() builds a fresh one."""
    import src.db_pg as db_pg

    monkeypatch.setenv("AGNES_DB_URL", _pg_url)
    db_pg.dispose()
    e1 = db_pg.get_engine()
    db_pg.dispose()
    e2 = db_pg.get_engine()
    assert e1 is not e2


def test_database_url_is_primary_agnes_db_url_aliased_with_warning(monkeypatch, caplog):
    """DATABASE_URL is the primary; AGNES_DB_URL still works but logs a deprecation warning."""
    import logging
    from src import db_pg

    db_pg.dispose()  # clear singleton

    # 1. DATABASE_URL alone: no warning.
    monkeypatch.delenv("AGNES_DB_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:y@localhost/z")
    with caplog.at_level(logging.WARNING, logger="src.db_pg"):
        assert db_pg._resolve_url() == "postgresql+psycopg://x:y@localhost/z"
    assert "AGNES_DB_URL" not in caplog.text

    # 2. AGNES_DB_URL alone: works, logs deprecation.
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("AGNES_DB_URL", "postgresql+psycopg://a:b@localhost/c")
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="src.db_pg"):
        assert db_pg._resolve_url() == "postgresql+psycopg://a:b@localhost/c"
    assert "AGNES_DB_URL is deprecated" in caplog.text

    # 3. Both set: DATABASE_URL wins, AGNES_DB_URL ignored, no warning.
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://x:y@localhost/z")
    monkeypatch.setenv("AGNES_DB_URL", "postgresql+psycopg://a:b@localhost/c")
    caplog.clear()
    with caplog.at_level(logging.WARNING, logger="src.db_pg"):
        assert db_pg._resolve_url() == "postgresql+psycopg://x:y@localhost/z"
    assert "AGNES_DB_URL" not in caplog.text


# ---------------------------------------------------------------------------
# Connection-pool sizing (AGNES_PG_POOL_SIZE / AGNES_PG_MAX_OVERFLOW /
# AGNES_PG_POOL_TIMEOUT_S) + the extraction-worker-role pool_size default.
# Live finding (2026-09): a worker replica running 2 facts-extraction passes
# (32 threads each) alongside 4 SharePoint crawls in ONE process, sharing
# ONE engine, exhausted the hardcoded 5+10 pool 30x/10min.
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _clean_pool_env(monkeypatch):
    for name in (
        "AGNES_PG_POOL_SIZE",
        "AGNES_PG_MAX_OVERFLOW",
        "AGNES_PG_POOL_TIMEOUT_S",
        "AGNES_WORKER_LANES",
        "AGNES_EXTRACTION_CONCURRENCY",
    ):
        monkeypatch.delenv(name, raising=False)


class TestPoolSettings:
    @pytest.mark.parametrize(
        ("env_var", "value", "expected"),
        [
            pytest.param("AGNES_PG_POOL_SIZE", "20", (20, 10, 30), id="pool_size"),
            pytest.param("AGNES_PG_MAX_OVERFLOW", "40", (5, 40, 30), id="max_overflow"),
            pytest.param("AGNES_PG_POOL_TIMEOUT_S", "5", (5, 10, 5), id="pool_timeout"),
        ],
    )
    def test_env_override(self, monkeypatch, env_var, value, expected):
        from src.db_pg import _resolve_pool_settings

        monkeypatch.setenv(env_var, value)
        assert _resolve_pool_settings() == expected

    def test_invalid_env_values_fall_back_to_defaults(self, monkeypatch):
        from src.db_pg import _resolve_pool_settings

        monkeypatch.setenv("AGNES_PG_POOL_SIZE", "not-a-number")
        monkeypatch.setenv("AGNES_PG_MAX_OVERFLOW", "also-bad")
        monkeypatch.setenv("AGNES_PG_POOL_TIMEOUT_S", "nope")
        assert _resolve_pool_settings() == (5, 10, 30)

    def test_non_extraction_process_keeps_plain_default_pool_size(self, monkeypatch):
        """A process not running the extraction lane (api, gateway, or a
        single-process all-in-one deployment) is unaffected by the
        worker-role default — matches every deployment before this knob
        existed."""
        from src.db_pg import _resolve_pool_settings

        monkeypatch.setenv("AGNES_WORKER_LANES", "heavy,light")
        assert _resolve_pool_settings()[0] == 5

    def test_extraction_lane_pool_size_defaults_to_concurrency_sum(self, monkeypatch):
        import app.instance_config as instance_config
        from src.db_pg import _resolve_pool_settings

        monkeypatch.setenv("AGNES_WORKER_LANES", "extraction")
        monkeypatch.setenv("AGNES_EXTRACTION_CONCURRENCY", "5")
        monkeypatch.setattr(
            instance_config,
            "get_value",
            lambda *keys, default=None: 10 if keys == ("extraction", "facts", "concurrency") else default,
        )
        pool_size, max_overflow, pool_timeout = _resolve_pool_settings()
        assert pool_size == 17
        assert (max_overflow, pool_timeout) == (10, 30)

    def test_extraction_lane_pool_size_reads_yaml_when_env_concurrency_unset(self, monkeypatch):
        import app.instance_config as instance_config
        from src.db_pg import _resolve_pool_settings

        monkeypatch.setenv("AGNES_WORKER_LANES", "extraction")

        def _get_value(*keys, default=None):
            if keys == ("extraction", "concurrency"):
                return 4
            if keys == ("extraction", "facts", "concurrency"):
                return 3
            return default

        monkeypatch.setattr(instance_config, "get_value", _get_value)
        assert _resolve_pool_settings()[0] == 9

    def test_extraction_lane_pool_size_capped_at_64(self, monkeypatch):
        import app.instance_config as instance_config
        from src.db_pg import _resolve_pool_settings

        monkeypatch.setenv("AGNES_WORKER_LANES", "extraction")
        monkeypatch.setenv("AGNES_EXTRACTION_CONCURRENCY", "24")
        monkeypatch.setattr(
            instance_config,
            "get_value",
            lambda *keys, default=None: 64 if keys == ("extraction", "facts", "concurrency") else default,
        )
        # 24 + 64 = 88, capped to 64.
        assert _resolve_pool_settings()[0] == 64

    def test_explicit_pool_size_env_wins_over_extraction_lane_default(self, monkeypatch):
        """An operator's explicit AGNES_PG_POOL_SIZE always wins, even on
        an extraction-lane process — the auto-sizing is only a DEFAULT."""
        import app.instance_config as instance_config
        from src.db_pg import _resolve_pool_settings

        monkeypatch.setenv("AGNES_WORKER_LANES", "extraction")
        monkeypatch.setenv("AGNES_PG_POOL_SIZE", "9")
        monkeypatch.setattr(
            instance_config,
            "get_value",
            lambda *keys, default=None: 64 if keys == ("extraction", "facts", "concurrency") else default,
        )
        assert _resolve_pool_settings()[0] == 9

    def test_get_engine_logs_resolved_pool_settings_once(self, _pg_url, monkeypatch, caplog):
        import logging

        import src.db_pg as db_pg

        db_pg.dispose()
        monkeypatch.setenv("AGNES_DB_URL", _pg_url)
        monkeypatch.setenv("AGNES_PG_POOL_SIZE", "17")
        with caplog.at_level(logging.INFO, logger="src.db_pg"):
            db_pg.get_engine()
        assert "pool_size=17" in caplog.text
        db_pg.dispose()


def test_worker_threads_that_drain_the_pool_leave_the_event_loop_a_connection(_pg_url, monkeypatch):
    import asyncio
    import threading

    import src.db_pg as db_pg
    from src.db_pg import LoopReservedQueuePool

    monkeypatch.setattr(db_pg, "_reserved_loop", None)
    engine = sa.create_engine(_pg_url, poolclass=LoopReservedQueuePool, pool_size=1, max_overflow=2, pool_timeout=10)
    holding = threading.Semaphore(0)
    release = threading.Event()
    served: list[int] = []

    def hold_a_connection() -> None:
        with engine.connect() as conn:
            holding.release()
            release.wait(timeout=30)
            served.append(conn.execute(sa.text("SELECT 1")).scalar_one())

    async def hold_from_a_worker_loop() -> None:
        hold_a_connection()

    def worker(on_its_own_loop: bool) -> None:
        if on_its_own_loop:
            asyncio.run(hold_from_a_worker_loop())
        else:
            hold_a_connection()

    app_loop = asyncio.new_event_loop()
    loop_thread = threading.Thread(target=app_loop.run_forever, daemon=True)
    loop_thread.start()

    async def register_the_app_loop() -> None:
        db_pg.reserve_connections_for_running_loop()

    async def on_the_app_loop() -> list[int]:
        with engine.connect() as first, engine.connect() as second:
            return [first.execute(sa.text("SELECT 1")).scalar_one(), second.execute(sa.text("SELECT 2")).scalar_one()]

    threads = [threading.Thread(target=worker, args=(index % 2 == 0,)) for index in range(6)]
    try:
        asyncio.run_coroutine_threadsafe(register_the_app_loop(), app_loop).result(timeout=10)
        for thread in threads:
            thread.start()
        assert holding.acquire(timeout=10)
        assert asyncio.run_coroutine_threadsafe(on_the_app_loop(), app_loop).result(timeout=30) == [1, 2]
    finally:
        release.set()
        for thread in threads:
            thread.join(timeout=60)
        app_loop.call_soon_threadsafe(app_loop.stop)
        loop_thread.join(timeout=10)
        app_loop.close()
        engine.dispose()
    assert served == [1] * 6


@pytest.mark.parametrize("thread_slots_in_force", [False, True], ids=["pool_limit", "thread_slots"])
def test_a_connection_timeout_names_what_holds_the_pool(_pg_url, monkeypatch, caplog, thread_slots_in_force):
    import logging
    import threading

    from src import db_pg
    from src.db_pg import LoopReservedQueuePool

    monkeypatch.setattr(db_pg, "_reserved_loop", object() if thread_slots_in_force else None)
    engine = sa.create_engine(_pg_url, poolclass=LoopReservedQueuePool, pool_size=1, max_overflow=0, pool_timeout=1)
    holding = threading.Event()
    release = threading.Event()

    def hold_the_only_connection() -> None:
        with engine.connect():
            holding.set()
            release.wait(timeout=30)

    holder = threading.Thread(target=hold_the_only_connection, name="pool-holder")
    holder.start()
    try:
        assert holding.wait(timeout=10)
        with caplog.at_level(logging.WARNING, logger="src.db_pg"):
            for _ in range(2):
                with pytest.raises(sa.exc.TimeoutError):
                    engine.connect()
    finally:
        release.set()
        holder.join(timeout=30)

    reports = [record for record in caplog.records if hasattr(record, "connection_holds")]
    assert len(reports) == 1
    [hold] = reports[0].connection_holds
    assert hold["phase"] == "held"
    assert hold["thread"] == "pool-holder"
    assert any("hold_the_only_connection" in caller for caller in hold["callers"])
    with engine.connect() as conn:
        assert conn.execute(sa.text("SELECT 1")).scalar_one() == 1
    assert not engine.pool._connection_holds._holds
    engine.dispose()
