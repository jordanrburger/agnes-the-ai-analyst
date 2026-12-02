"""``POST /api/query`` after the body moved into ``run_catalog_query``.

Artifacts' live data (wave 2) must not be able to reach data an analyst
typing the same SQL could not, and the only way to guarantee that is for
both to run ONE implementation: the route is now a projection of
:func:`app.api.query.run_catalog_query`, and the artifacts runner calls the
same function. These tests pin both halves of that claim —

1. the route answers exactly as it did (columns, rows, ``row_count``,
   ``truncated``, ``bytes_scanned``, RBAC refusal, audit row), and
2. a direct, non-HTTP call runs under the SAME authority, so the extraction
   did not create a back door that skips the guards.
"""

from __future__ import annotations

import pytest


@pytest.fixture
def orders(seeded_app, mock_extract_factory):
    """One granted local table, one ungranted one, on a real DuckDB."""
    from src.db import get_system_db
    from src.orchestrator import SyncOrchestrator
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.users import UserRepository
    from tests.conftest import grant_table_via_package

    env = seeded_app["env"]
    mock_extract_factory(
        "keboola",
        [
            {
                "name": "orders",
                "data": [
                    {"id": "1", "amount": "100"},
                    {"id": "2", "amount": "150"},
                    {"id": "3", "amount": "300"},
                ],
            },
            {"name": "secrets", "data": [{"id": "9", "amount": "1"}]},
        ],
    )
    SyncOrchestrator(analytics_db_path=env["analytics_db"]).rebuild()

    conn = get_system_db()
    try:
        registry = TableRegistryRepository(conn)
        for table_id, name in (("tbl_orders", "orders"), ("tbl_secrets", "secrets")):
            registry.register(
                id=table_id,
                name=name,
                source_type="keboola",
                query_mode="local",
            )
        users = UserRepository(conn)
        users.create(id="u_reader", email="reader@example.com", name="Reader")
        grant_table_via_package(conn, "tbl_orders", "u_reader", group_name="Readers")
    finally:
        conn.close()

    from app.auth.jwt import create_access_token

    return {
        **seeded_app,
        "reader": {"id": "u_reader", "email": "reader@example.com"},
        # The system-state connection the route's ``_get_db`` dependency
        # yields on a DuckDB instance; a Postgres one yields ``None``.
        "conn": get_system_db(),
        "reader_token": create_access_token("u_reader", "reader@example.com"),
    }


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _post(orders, sql: str, **body):
    return orders["client"].post("/api/query", json={"sql": sql, **body}, headers=_auth(orders["reader_token"]))


# -- the route is unchanged ---------------------------------------------


def test_the_route_still_answers_a_local_select(orders):
    r = _post(orders, "SELECT id, amount FROM orders ORDER BY id")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["columns"] == ["id", "amount"]
    assert [row[0] for row in body["rows"]] == ["1", "2", "3"]
    assert body["row_count"] == 3
    assert body["truncated"] is False
    assert body["bytes_scanned"] is None
    assert body["row_scope"] is None


def test_the_route_still_truncates_at_the_requested_limit(orders, monkeypatch):
    sql = "SELECT id FROM orders ORDER BY id"
    body = _post(orders, sql, limit=2).json()
    assert (body["row_count"], body["truncated"], body["truncated_reason"], body["truncated_limit"]) == (
        2,
        True,
        "limit",
        2,
    )

    monkeypatch.setenv("AGNES_MAX_QUERY_ROWS", "2")
    tied = _post(orders, sql, limit=2).json()
    assert (tied["rows"], tied["truncated_reason"], tied["truncated_limit"]) == (body["rows"], "row_ceiling", 2)


def test_the_route_still_refuses_a_write_statement(orders):
    assert _post(orders, "DELETE FROM orders").status_code == 400


def test_the_route_still_refuses_a_table_the_caller_was_not_granted(orders):
    assert _post(orders, "SELECT * FROM secrets").status_code == 403


def test_the_route_still_writes_an_audit_row(orders):
    from src.repositories import audit_repo

    _post(orders, "SELECT id FROM orders").json()
    rows = audit_repo().query(action_prefix="query.", limit=50)
    rows = rows[0] if isinstance(rows, tuple) else rows
    assert [r for r in rows if r["user_id"] == "u_reader"], rows


# -- the extracted function is the same authority ------------------------


def test_run_catalog_query_returns_the_same_answer_as_the_route(orders):
    from app.api.query import run_catalog_query

    route = _post(orders, "SELECT id, amount FROM orders ORDER BY id").json()
    result = run_catalog_query(
        "SELECT id, amount FROM orders ORDER BY id", user=orders["reader"], max_rows=1000, conn=orders["conn"]
    )
    assert list(result.columns) == route["columns"]
    assert [list(row) for row in result.rows] == [list(row) for row in route["rows"]]
    assert result.truncated is False
    assert result.bytes_scanned is None
    assert result.duration_ms >= 0


def test_run_catalog_query_enforces_rbac_for_a_non_http_caller(orders):
    """The whole point of sharing the implementation: no back door."""
    from fastapi import HTTPException

    from app.api.query import run_catalog_query

    with pytest.raises(HTTPException) as exc:
        run_catalog_query("SELECT * FROM secrets", user=orders["reader"], max_rows=10, conn=orders["conn"])
    assert exc.value.status_code == 403


def test_run_catalog_query_enforces_the_select_only_guard(orders):
    from fastapi import HTTPException

    from app.api.query import run_catalog_query

    with pytest.raises(HTTPException) as exc:
        run_catalog_query("DELETE FROM orders", user=orders["reader"], max_rows=10, conn=orders["conn"])
    assert exc.value.status_code == 400


def test_run_catalog_query_honours_max_rows(orders):
    from app.api.query import run_catalog_query

    result = run_catalog_query(
        "SELECT id FROM orders ORDER BY id", user=orders["reader"], max_rows=1, conn=orders["conn"]
    )
    assert len(result.rows) == 1
    assert result.truncated is True


def test_a_timeout_is_armed_only_when_one_is_asked_for(orders):
    """The route passes no ``timeout_s``; the artifacts runner does."""
    from app.api.query import _arm_query_deadline, run_catalog_query

    assert _arm_query_deadline(object(), None) is None
    assert _arm_query_deadline(object(), 0) is None
    result = run_catalog_query(
        "SELECT id FROM orders", user=orders["reader"], max_rows=10, timeout_s=30, conn=orders["conn"]
    )
    assert len(result.rows) == 3


@pytest.mark.parametrize("timeout_s", [None, 30])
def test_the_deadline_reaches_a_databricks_statement(orders, monkeypatch, timeout_s):
    """A warehouse statement never runs on the analytics connection the
    DuckDB watchdog interrupts, so the remaining budget must travel with it
    -- and nothing changes for a caller that set no deadline."""
    from app.api.query import run_catalog_query

    seen: dict = {}

    def _execute(plan, limit, user_id, *, timeout_s=None):
        seen["timeout_s"] = timeout_s
        return ["id"], [("1",)], False, 8

    monkeypatch.setattr("app.api.query._databricks_remote_plan", lambda *a, **k: {"sql": "SELECT 1"})
    monkeypatch.setattr("app.api.query._execute_databricks_plan", _execute)
    run_catalog_query(
        "SELECT id FROM orders", user=orders["reader"], max_rows=10, timeout_s=timeout_s, conn=orders["conn"]
    )
    if timeout_s is None:
        assert seen["timeout_s"] is None
    else:
        assert 0 < seen["timeout_s"] <= timeout_s


# A statement that runs far longer than any test timeout, unless interrupted.
_ENDLESS = "max(hash(a.range * b.range)) FROM range(1000000) a, range(1000000) b"


def _interrupted_detail(orders, sql: str, user: dict) -> str:
    from fastapi import HTTPException

    from app.api.query import run_catalog_query

    with pytest.raises(HTTPException) as exc:
        run_catalog_query(sql, user=user, max_rows=10, timeout_s=0.3, conn=orders["conn"])
    assert exc.value.status_code == 400
    return str(exc.value.detail)


def test_a_timeout_interrupts_an_analytics_statement(orders):
    detail = _interrupted_detail(orders, f"SELECT {_ENDLESS}, (SELECT count(*) FROM orders)", orders["reader"])
    assert "timed out" in detail


def test_a_timeout_interrupts_an_internal_table_statement_the_same_way(orders):
    """Internal tables short-circuit before the analytics connection exists;
    the deadline must still reach them, with the same error the analytics
    path gives, or an artifact refresh over ``agnes_*`` has no deadline."""
    admin = {"id": "admin1", "email": "admin@test.com"}
    analytics = _interrupted_detail(orders, f"SELECT {_ENDLESS}, (SELECT count(*) FROM orders)", admin)
    internal = _interrupted_detail(orders, f"SELECT {_ENDLESS}, (SELECT count(*) FROM agnes_sessions)", admin)
    assert internal == analytics


def test_a_grant_revoked_between_two_runs_of_one_refresh_refuses_the_second(orders):
    from fastapi import HTTPException

    from src.artifacts.data_reads import read_fresh
    from src.artifacts.query_runner import CatalogRunner
    from src.repositories import user_group_members_repo

    runner = CatalogRunner()

    @read_fresh
    def refresh():
        first = runner.run("SELECT id FROM orders ORDER BY id", user=orders["reader"], max_rows=10, timeout_s=30)
        user_group_members_repo().remove_user_from_all_groups("u_reader")
        with pytest.raises(HTTPException) as refused:
            runner.run("SELECT amount FROM orders", user=orders["reader"], max_rows=10, timeout_s=30)
        return first, refused.value

    first, refused = refresh()
    assert [row[0] for row in first.rows] == ["1", "2", "3"]
    assert refused.status_code == 403


def test_live_data_runs_skip_the_semantic_advisory_the_route_still_returns(orders, monkeypatch):
    from src.artifacts.query_runner import CatalogRunner

    asked: list[str] = []
    advisory = {"status": "warning", "issues": []}

    def validate(sql, user, conn, *, target_engine="duckdb"):
        asked.append(sql)
        return advisory

    monkeypatch.setattr("app.api.semantic_models.semantic_validation_for_query", validate)
    result = CatalogRunner().run("SELECT id FROM orders", user=orders["reader"], max_rows=10, timeout_s=30)
    assert len(result.rows) == 3
    assert result.semantic_validation is None
    assert asked == []

    body = _post(orders, "SELECT id FROM orders").json()
    assert body["semantic_validation"] == advisory
    assert len(asked) == 1


def test_one_run_reads_each_private_collection_owner_once_and_keeps_nothing(orders, monkeypatch):
    from src import request_memo
    from src.artifacts.data_reads import read_fresh
    from src.artifacts.query_runner import CatalogRunner
    from src.repositories import file_corpora_repo, users_repo

    owners = {f"u_owner{n}" for n in range(3)}
    for owner in sorted(owners):
        users_repo().create(id=owner, email=f"{owner}@example.com", name=owner)
        file_corpora_repo().create(name=owner, slug=f"private-{owner}", description=None, created_by=owner)

    repo_class = type(users_repo())
    real_get = repo_class.get_by_id
    fetched: list[str] = []

    def counting(self, user_id, *args, **kwargs):
        fetched.append(user_id)
        return real_get(self, user_id, *args, **kwargs)

    monkeypatch.setattr(repo_class, "get_by_id", counting)
    admin = {"id": "admin1", "email": "admin@test.com"}

    @read_fresh
    def refresh():
        runs = []
        for _ in range(2):
            fetched.clear()
            CatalogRunner().run("SELECT id FROM orders", user=admin, max_rows=10, timeout_s=30)
            runs.append([user_id for user_id in fetched if user_id in owners])
        return runs, request_memo.active()

    runs, memo_left = refresh()
    for owner_reads in runs:
        assert set(owner_reads) == owners
        assert len(owner_reads) <= len(owners)
    assert memo_left is False
