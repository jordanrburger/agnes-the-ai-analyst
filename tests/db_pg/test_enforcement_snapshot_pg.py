from __future__ import annotations

import threading

import pytest
import sqlalchemy as sa

pytestmark = pytest.mark.pg_only


@pytest.fixture
def pg_modes(state_backend, tmp_path, monkeypatch, pg_engine):
    if state_backend != "pg":
        pytest.skip("the enforcement snapshot and its epoch are Postgres-only")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.delenv("BIGQUERY_PROJECT", raising=False)
    from src.source_access import modes

    modes.reset_enforcement_cache()
    yield pg_engine
    modes.reset_enforcement_cache()


def _connection(cid: str, mode: str, *, default: bool) -> None:
    from src.repositories import source_connections_repo

    source_connections_repo().create(
        id=cid,
        name=cid,
        source_type="bigquery",
        config={"project": "data-prj", "enforcement_mode": mode},
        token_env=None,
        is_default=default,
    )


def _set_connection_mode(cid: str, mode: str) -> None:
    from src.repositories import source_connections_repo

    source_connections_repo().update(cid, config={"project": "data-prj", "enforcement_mode": mode})


def _register(table_id: str, *, override: str | None = None) -> None:
    from src.repositories import table_registry_repo

    repo = table_registry_repo()
    repo.register(
        id=table_id,
        name=table_id,
        source_type="bigquery",
        bucket="fin",
        source_table=table_id,
        query_mode="remote",
    )
    if override is not None:
        repo.set_enforcement_mode(table_id, override)


def _set_override(table_id: str, override: str | None) -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().set_enforcement_mode(table_id, override)


def _epoch(engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(sa.text("SELECT epoch FROM bigquery_enforcement_epoch WHERE id = 1")).scalar() or 0)


def test_scenario_a_a_row_read_before_the_writes_is_decided_from_one_snapshot(pg_modes):
    from src.repositories import table_registry_repo
    from src.source_access import modes

    _connection("bq", "passthrough", default=True)
    _register("a")
    row_at_s0 = table_registry_repo().get("a")
    assert modes.ModeResolver().mode(row_at_s0) == "passthrough"

    _set_override("a", "passthrough")
    _set_connection_mode("bq", "service")

    assert modes.ModeResolver().mode(row_at_s0) == "passthrough"
    assert modes.effective_enforcement_mode(row_at_s0) == "passthrough"


@pytest.mark.parametrize("between_step", ["epoch", "registry", "connections"])
def test_scenario_b_writes_committed_during_the_load_are_not_seen(pg_modes, between_step):
    from src.source_access import modes

    _connection("bq", "service", default=True)
    _register("a", override="passthrough")
    fired: list[str] = []

    def _writes_land(step: str) -> None:
        if step != between_step or fired:
            return
        fired.append(step)
        done = threading.Event()

        def _writer() -> None:
            _set_connection_mode("bq", "passthrough")
            _set_override("a", None)
            done.set()

        worker = threading.Thread(target=_writer)
        worker.start()
        worker.join(timeout=30)
        assert done.is_set()

    snapshot = modes.load_snapshot(between=_writes_land)

    assert fired == [between_step]
    assert snapshot.mode({"id": "a", "source_type": "bigquery"}) == "passthrough"
    assert modes.bigquery_read_posture(snapshot).any_passthrough is True
    assert modes.ModeResolver().mode({"id": "a", "source_type": "bigquery"}) == "passthrough"


@pytest.mark.parametrize("between_step", ["epoch", "registry", "connections"])
def test_scenario_b_a_load_torn_across_the_writes_would_read_service(pg_modes, between_step):
    from src.repositories import source_connections_repo, table_registry_repo
    from src.source_access import modes

    _connection("bq", "passthrough", default=True)
    _register("a")
    fired: list[str] = []

    def _writes_land(step: str) -> None:
        if step != between_step or fired:
            return
        fired.append(step)
        done = threading.Event()

        def _writer() -> None:
            _set_override("a", "passthrough")
            _set_connection_mode("bq", "service")
            done.set()

        worker = threading.Thread(target=_writer)
        worker.start()
        worker.join(timeout=30)
        assert done.is_set()

    snapshot = modes.load_snapshot(between=_writes_land)

    assert fired == [between_step]
    assert table_registry_repo().get("a")["enforcement_mode"] == "passthrough"
    assert source_connections_repo().get("bq")["config"]["enforcement_mode"] == "service"
    assert snapshot.mode({"id": "a", "source_type": "bigquery"}) == "passthrough"
    assert modes.bigquery_read_posture(snapshot).any_passthrough is True


def test_every_bigquery_writer_bumps_the_epoch_and_others_do_not(pg_modes):
    engine = pg_modes
    start = _epoch(engine)
    _connection("bq", "service", default=True)
    after_connection = _epoch(engine)
    assert after_connection > start

    _register("a")
    after_register = _epoch(engine)
    assert after_register > after_connection

    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO table_registry (id, name, source_type, query_mode) VALUES ('a', 'a', 'bigquery', 'remote') "
                "ON CONFLICT (id) DO UPDATE SET source_type = EXCLUDED.source_type, query_mode = 'remote'"
            )
        )
    after_upsert = _epoch(engine)
    assert after_upsert > after_register

    with engine.begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO table_registry (id, name, source_type, query_mode) VALUES ('k', 'k', 'keboola', 'local')"
            )
        )
        conn.execute(sa.text("UPDATE table_registry SET description = 'x' WHERE id = 'k'"))
    assert _epoch(engine) == after_upsert

    with engine.begin() as conn:
        conn.execute(sa.text("UPDATE table_registry SET source_type = 'bigquery' WHERE id = 'k'"))
    after_retype = _epoch(engine)
    assert after_retype > after_upsert

    with engine.begin() as conn:
        conn.execute(sa.text("DELETE FROM table_registry WHERE id = 'k'"))
    assert _epoch(engine) > after_retype


def test_a_cached_snapshot_costs_one_statement_and_a_request_none_after_the_first(pg_modes):
    from src.db_pg import get_engine
    from src.source_access import modes

    _connection("bq", "passthrough", default=True)
    _register("a")
    modes.current_snapshot()
    statements: list[str] = []

    def _count(conn, cursor, statement, *_args):
        statements.append(statement)

    engine = get_engine()
    sa.event.listen(engine, "before_cursor_execute", _count)
    try:
        first = modes.current_snapshot()
        assert len(statements) == 1
        with modes.enforcement_snapshot_scope():
            for _ in range(5):
                assert modes.current_snapshot() is first
                modes.ModeResolver().mode({"id": "a", "source_type": "bigquery"})
        assert len(statements) == 2
        _set_override("a", "service")
        statements.clear()
        fresh = modes.current_snapshot()
        assert fresh is not first
        assert fresh.mode({"id": "a", "source_type": "bigquery"}) == "service"
    finally:
        sa.event.remove(engine, "before_cursor_execute", _count)


def test_an_unreadable_epoch_is_a_typed_failure(pg_modes):
    from src.source_access import modes
    from src.source_access.refusals import EnforcementUnresolvable

    with pg_modes.begin() as conn:
        conn.execute(sa.text("DROP TABLE bigquery_enforcement_epoch CASCADE"))
    with pytest.raises(EnforcementUnresolvable) as exc:
        modes.current_snapshot()
    assert exc.value.cause == "registry_unreadable"
