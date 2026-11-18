from __future__ import annotations

import threading
import time

import pytest
import sqlalchemy as sa

from src.db_pg import _apply_statement_bound, bounded_statements, capped_statements, install_statement_bounds


@pytest.fixture
def bounded_engine(pg_engine):
    install_statement_bounds(pg_engine)
    return pg_engine


def test_a_bounded_statement_is_cancelled_at_the_bound(bounded_engine):
    with bounded_statements(200), pytest.raises(sa.exc.OperationalError) as caught:
        with bounded_engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_sleep(5)"))
    assert caught.value.orig.sqlstate == "57014"


def test_a_bounded_lock_wait_gives_up_at_the_bound(bounded_engine):
    with bounded_engine.begin() as conn:
        conn.execute(sa.text("CREATE TABLE bounded_lock_probe (id int primary key, v int)"))
        conn.execute(sa.text("INSERT INTO bounded_lock_probe VALUES (1, 0)"))
    held = threading.Event()
    release = threading.Event()

    def _hold_row_lock() -> None:
        with bounded_engine.begin() as conn:
            conn.execute(sa.text("SELECT v FROM bounded_lock_probe WHERE id = 1 FOR UPDATE"))
            held.set()
            release.wait(10)

    holder = threading.Thread(target=_hold_row_lock)
    holder.start()
    try:
        assert held.wait(10)
        with bounded_statements(200), pytest.raises(sa.exc.OperationalError) as caught:
            with bounded_engine.begin() as conn:
                conn.execute(sa.text("UPDATE bounded_lock_probe SET v = 1 WHERE id = 1"))
        assert caught.value.orig.sqlstate in {"55P03", "57014"}
    finally:
        release.set()
        holder.join(10)


def test_statements_outside_the_block_are_not_bounded(bounded_engine):
    with bounded_statements(200):
        pass
    with bounded_engine.begin() as conn:
        assert conn.execute(sa.text("SELECT current_setting('statement_timeout')")).scalar() == "0"
        conn.execute(sa.text("SELECT pg_sleep(0.4)"))


def test_the_bound_is_local_to_its_transaction(bounded_engine):
    with bounded_statements(1500):
        with bounded_engine.begin() as conn:
            applied = conn.execute(sa.text("SELECT current_setting('lock_timeout')")).scalar()
            assert applied.endswith("ms") and 0 < int(applied[:-2]) <= 1500
    with bounded_engine.connect() as conn:
        assert conn.execute(sa.text("SELECT current_setting('lock_timeout')")).scalar() == "0"


def test_installing_twice_registers_one_listener(bounded_engine):
    install_statement_bounds(bounded_engine)
    assert sa.event.contains(bounded_engine, "before_cursor_execute", _apply_statement_bound)


def test_nested_bounds_share_the_remaining_budget(bounded_engine):
    with bounded_statements(300), pytest.raises(sa.exc.OperationalError) as caught:
        with bounded_engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_sleep(0.2)"))
        with bounded_statements(5000), bounded_engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_sleep(1)"))
    assert caught.value.orig.sqlstate == "57014"


def test_each_statement_in_one_transaction_gets_the_time_left(bounded_engine):
    with (
        bounded_statements(300),
        pytest.raises(sa.exc.OperationalError) as caught,
        bounded_engine.begin() as conn,
    ):
        conn.execute(sa.text("SELECT pg_sleep(0.2)"))
        conn.execute(sa.text("SELECT pg_sleep(0.2)"))
    assert caught.value.orig.sqlstate == "57014"


def test_a_capped_statement_is_cancelled_at_the_cap(bounded_engine):
    with capped_statements(200), pytest.raises(sa.exc.OperationalError) as caught:
        with bounded_engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_sleep(5)"))
    assert caught.value.orig.sqlstate == "57014"


def test_the_item_bound_of_a_crawl_caps_each_statement_instead_of_the_whole_ingest(bounded_engine, monkeypatch):
    from connectors.sharepoint import crawler

    monkeypatch.setattr(crawler, "_item_timeout_seconds", lambda: 1)

    @crawler._within_item_db_bound
    def ingest() -> None:
        time.sleep(1.2)
        with bounded_engine.begin() as conn:
            conn.execute(sa.text("SELECT pg_sleep(0.1)"))

    ingest()
