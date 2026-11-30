from __future__ import annotations

import asyncio
import contextlib
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

RTYPE = "marketplace_plugin"
RID = "acme/memo"


@pytest.fixture
def granted(seeded_app_both, monkeypatch):
    from app.auth import access
    from app.auth.group_sync import ensure_everyone_membership
    from src.repositories import resource_grants_repo, user_groups_repo

    group = user_groups_repo().get_by_name("Everyone")["id"]
    ensure_everyone_membership("analyst1", added_by="test")
    grant_id = resource_grants_repo().create(group_id=group, resource_type=RTYPE, resource_id=RID, assigned_by="t")
    calls = []
    repo_type = type(resource_grants_repo())
    real = repo_type.has_grant
    monkeypatch.setattr(
        repo_type, "has_grant", lambda self, *args, **kwargs: calls.append(1) or real(self, *args, **kwargs)
    )
    return SimpleNamespace(
        grant_id=grant_id,
        group=group,
        calls=calls,
        reaches=lambda: access.has_explicit_grant("analyst1", RTYPE, RID),
    )


def _scope(method: str = "GET"):
    from src.request_memo import read_memo_scope

    return asynccontextmanager(read_memo_scope)(SimpleNamespace(method=method))


def test_a_grant_changed_within_the_request_is_not_stale(granted, state_backend):
    if state_backend != "pg":
        pytest.skip("repository reads are memoized on the Postgres backend")
    from src.repositories import resource_grants_repo

    async def run():
        async with _scope():
            assert granted.reaches() and granted.reaches()
            assert len(granted.calls) == 1
            resource_grants_repo().delete(granted.grant_id)
            assert granted.reaches() is False
            resource_grants_repo().create(group_id=granted.group, resource_type=RTYPE, resource_id=RID, assigned_by="t")
            assert granted.reaches() is True

    asyncio.run(run())


def test_nothing_is_remembered_by_a_mutating_request_or_after_the_scope_closes(granted):
    async def run():
        async with _scope("POST"):
            assert granted.reaches() and granted.reaches()
        assert len(granted.calls) == 2
        closed = asyncio.Event()

        async def outlives():
            await closed.wait()
            return granted.reaches() and granted.reaches()

        async with _scope():
            assert granted.reaches()
            task = asyncio.create_task(outlives())
            await asyncio.sleep(0)
        before = len(granted.calls)
        closed.set()
        assert await task
        assert len(granted.calls) == before + 2

    asyncio.run(run())


def test_a_remembered_admin_answer_does_not_reach_a_view_as_subject(granted):
    from app.auth import access, view_as

    ticket = view_as.ViewAsTicket(
        viewer_user_id="analyst1", viewer_email="v@test.com", target_user_id="admin1", target_email="admin@test.com"
    )

    async def run():
        async with _scope():
            assert access.can_access("admin1", RTYPE, "acme/ungranted") is True
            token = view_as.set_active_for_request(ticket)
            try:
                assert access.can_access("admin1", RTYPE, "acme/ungranted") is False
                assert access.has_explicit_grant("admin1", RTYPE, "acme/ungranted") is False
            finally:
                view_as.reset_for_request(token)

    asyncio.run(run())


@pytest.fixture
def counted_user_reads(seeded_app_both, state_backend, monkeypatch):
    if state_backend != "pg":
        pytest.skip("repository reads are memoized on the Postgres backend")
    from src.repositories import users_repo
    from src.request_memo import memoized_repo_read

    calls = []
    repo_type = type(users_repo())
    real = repo_type.get_by_id.__wrapped__
    monkeypatch.setattr(
        repo_type,
        "get_by_id",
        memoized_repo_read("users")(lambda self, user_id: calls.append(user_id) or real(self, user_id)),
    )
    return calls


def test_a_row_written_within_the_request_is_read_fresh(counted_user_reads):
    from src.repositories import users_repo

    original = users_repo().get_by_id("analyst1")["name"]

    async def run():
        async with _scope():
            first = users_repo().get_by_id("analyst1")
            first["name"] = "changed by a caller"
            assert users_repo().get_by_id("analyst1")["name"] == original
            assert len(counted_user_reads) == 2
            users_repo().update("analyst1", name="Renamed in request")
            assert users_repo().get_by_id("analyst1")["name"] == "Renamed in request"
            assert len(counted_user_reads) == 3

    try:
        asyncio.run(run())
    finally:
        users_repo().update("analyst1", name=original)


def test_the_app_wide_memo_holds_one_get_request_only(counted_user_reads):
    from src.repositories import users_repo
    from src.request_memo import ReadMemoMiddleware, active

    async def endpoint(scope, receive, send):
        users_repo().get_by_id("analyst1")
        users_repo().get_by_id("analyst1")
        await send({"type": "http.response.start", "status": 200, "headers": []})
        users_repo().get_by_id("analyst1")
        await send({"type": "http.response.body", "body": b""})

    async def nothing():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def discard(message):
        return None

    async def request(method):
        await ReadMemoMiddleware(endpoint)({"type": "http", "method": method}, nothing, discard)

    async def run():
        await request("GET")
        assert len(counted_user_reads) == 2
        await request("GET")
        assert len(counted_user_reads) == 4
        await request("POST")
        assert len(counted_user_reads) == 7
        assert not active()

    asyncio.run(run())


_DEACTIVATE = "UPDATE users SET active = false WHERE id = 'analyst1'"
_PREPARED = "PREPARE deactivate_user AS " + _DEACTIVATE


@pytest.mark.parametrize(
    ("setup", "statement", "deactivates"),
    [
        (None, "/* SELECT */ " + _DEACTIVATE, True),
        (None, "UPDATE public . users SET active = false WHERE id = 'analyst1'", True),
        (None, 'UPDATE "public"."users" SET active = false WHERE id = \'analyst1\'', True),
        (None, "WITH x AS (UPDATE /* t */ users SET active = false WHERE id = 'analyst1' RETURNING id) SELECT 1", True),
        (None, "WITH x AS (UPDATE -- t\n users SET active = false WHERE id = 'analyst1' RETURNING id) SELECT 1", True),
        (None, "SELECT 1; " + _DEACTIVATE, True),
        (None, "-- note\r" + _DEACTIVATE, True),
        (None, "UPDATE U&\"users\" SET active = false WHERE id = 'analyst1'", True),
        (_PREPARED, "EXECUTE deactivate_user", True),
        (None, "nonsense not valid sql", False),
    ],
)
def test_a_raw_write_in_any_spelling_is_seen_within_the_request(counted_user_reads, setup, statement, deactivates):
    import sqlalchemy as sa

    from src.db_pg import get_engine
    from src.repositories import users_repo

    conn = get_engine().connect()
    if setup:
        conn.execution_options(no_parameters=True).exec_driver_sql(setup)
        conn.commit()

    async def run():
        async with _scope():
            assert users_repo().get_by_id("analyst1")["active"] is True
            assert len(counted_user_reads) == 1
            try:
                conn.execution_options(no_parameters=True).exec_driver_sql(statement)
                conn.commit()
            except sa.exc.DBAPIError:
                conn.rollback()
            assert users_repo().get_by_id("analyst1")["active"] is not deactivates
            assert len(counted_user_reads) == 2

    try:
        asyncio.run(run())
    finally:
        if setup:
            conn.exec_driver_sql("DEALLOCATE deactivate_user")
            conn.commit()
        conn.close()
        with get_engine().begin() as restore:
            restore.execute(sa.text("UPDATE users SET active = true WHERE id = 'analyst1'"))


def test_repositories_on_different_engines_never_share_a_remembered_row():
    from src.request_memo import memoized_repo_read

    calls = []

    class Repo:
        def __init__(self, engine):
            self._engine = engine

        @memoized_repo_read("users")
        def get_by_id(self, user_id):
            calls.append(self._engine.name)
            return {"id": user_id, "active": self._engine.name == "a"}

    class Unbacked:
        @memoized_repo_read("users")
        def get_by_id(self, user_id):
            calls.append(None)
            return {"id": user_id}

    engine_a, engine_b = SimpleNamespace(name="a"), SimpleNamespace(name="b")

    async def run():
        async with _scope():
            assert Repo(engine_a).get_by_id("u1")["active"] is True
            assert Repo(engine_b).get_by_id("u1")["active"] is False
            assert Repo(engine_a).get_by_id("u1")["active"] is True
            assert calls == ["a", "b"]
            Unbacked().get_by_id("u1")
            Unbacked().get_by_id("u1")
            assert calls == ["a", "b", None, None]

    asyncio.run(run())


def _run_sql(statement):
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        conn.execution_options(no_parameters=True).exec_driver_sql(statement)
        conn.commit()


def _reactivate():
    _run_sql("UPDATE users SET active = true WHERE id = 'analyst1'")


def test_a_closed_read_memo_stays_in_place_for_nested_memos(counted_user_reads):
    from app.auth import super_admin
    from src.request_memo import ensure_request_memo, operation_memo, request_memo

    async def run():
        async with _scope():
            _run_sql("DELETE FROM user_groups WHERE name = 'no such group for the memo probe'")
            with ensure_request_memo(), request_memo(), operation_memo():
                assert super_admin._user_row("analyst1")["active"] is True
                _run_sql(_DEACTIVATE)
                assert super_admin._user_row("analyst1")["active"] is False

    try:
        asyncio.run(run())
    finally:
        _reactivate()


def test_a_select_calling_a_writing_repository_function_closes_the_memo(counted_user_reads, monkeypatch):
    from src import request_memo
    from src.repositories import users_repo

    _run_sql(
        "CREATE OR REPLACE FUNCTION memo_probe_deactivate() RETURNS void LANGUAGE sql AS "
        "$$ UPDATE users SET active = false WHERE id = 'analyst1' $$"
    )
    monkeypatch.setattr(
        request_memo, "REPOSITORY_FUNCTIONS", request_memo.REPOSITORY_FUNCTIONS | {"memo_probe_deactivate"}
    )
    request_memo._classify_cached.cache_clear()

    async def run():
        async with _scope():
            assert users_repo().get_by_id("analyst1")["active"] is True
            _run_sql("SELECT memo_probe_deactivate()")
            assert users_repo().get_by_id("analyst1")["active"] is False

    try:
        asyncio.run(run())
    finally:
        request_memo._classify_cached.cache_clear()
        _run_sql("DROP FUNCTION IF EXISTS memo_probe_deactivate()")
        _reactivate()


def test_a_memo_nested_inside_a_request_is_cleared_by_a_write(counted_user_reads):
    from app.auth import super_admin
    from src.request_memo import operation_memo, without_request_memo

    async def run():
        async with _scope():
            with without_request_memo(), operation_memo():
                assert super_admin._user_row("analyst1")["active"] is True
                _run_sql(_DEACTIVATE)
                assert super_admin._user_row("analyst1")["active"] is False

    try:
        asyncio.run(run())
    finally:
        _reactivate()


class _Abort(Exception):
    pass


def test_rows_read_after_a_write_that_rolls_back_are_not_remembered(counted_user_reads):
    from src.chat_channels import contributions
    from src.db_pg import bound_transaction, get_engine
    from src.repositories import users_repo

    original = users_repo().get_by_id("analyst1")["name"]

    async def run():
        async with _scope():
            try:
                with bound_transaction():
                    with get_engine().connect() as conn:
                        conn.execution_options(no_parameters=True).exec_driver_sql(
                            "UPDATE users SET name = 'Never committed' WHERE id = 'analyst1'"
                        )
                    assert contributions._user("analyst1")["name"] == "Never committed"
                    raise _Abort
            except _Abort:
                pass
            assert contributions._user("analyst1")["name"] == original
            assert users_repo().get_by_id("analyst1")["name"] == original

    asyncio.run(run())


def _rename(name):
    _run_sql(f"UPDATE users SET name = '{name}' WHERE id = 'analyst1'")


def test_a_write_clears_memos_hidden_behind_nested_scopes(counted_user_reads):
    from app.auth import super_admin
    from src.request_memo import operation_memo, without_request_memo

    async def run():
        async with _scope():
            with without_request_memo(), operation_memo():
                assert super_admin._user_row("analyst1")["active"] is True
                with without_request_memo(), operation_memo():
                    _run_sql(_DEACTIVATE)
                assert super_admin._user_row("analyst1")["active"] is False

    try:
        asyncio.run(run())
    finally:
        _reactivate()


def test_a_rollback_sent_as_sql_drops_rows_read_through_the_write(counted_user_reads):
    from src.chat_channels import contributions
    from src.db_pg import bound_connection, get_engine
    from src.repositories import users_repo

    original = users_repo().get_by_id("analyst1")["name"]

    async def run():
        async with _scope():
            with get_engine().connect() as conn:
                raw = conn.execution_options(no_parameters=True)
                raw.exec_driver_sql("UPDATE users SET name = 'Rolled back' WHERE id = 'analyst1'")
                with bound_connection(conn):
                    assert contributions._user("analyst1")["name"] == "Rolled back"
                raw.exec_driver_sql("ROLLBACK")
                assert contributions._user("analyst1")["name"] == original

    asyncio.run(run())


def test_a_row_cached_while_a_write_is_in_flight_is_dropped_at_commit(counted_user_reads):
    from src.chat_channels import contributions
    from src.db_pg import get_engine
    from src.repositories import users_repo

    original = users_repo().get_by_id("analyst1")["name"]

    async def run():
        async with _scope():
            with get_engine().connect() as conn:
                conn.execution_options(no_parameters=True).exec_driver_sql(
                    "UPDATE users SET name = 'Committed later' WHERE id = 'analyst1'"
                )
                assert contributions._user("analyst1")["name"] == original
                conn.commit()
            assert contributions._user("analyst1")["name"] == "Committed later"

    try:
        asyncio.run(run())
    finally:
        _rename(original)


@pytest.mark.parametrize("nested", [False, True], ids=["request_memo", "nested_operation_memo"])
def test_a_read_in_flight_during_a_write_does_not_store_its_old_result(nested):
    import contextvars
    import threading

    from src.request_memo import memoized, note_cursor_execute, operation_memo, without_request_memo

    started = threading.Event()
    resume = threading.Event()
    seen = {}

    def slow_read():
        started.set()
        resume.wait(timeout=5)
        return "before the write"

    def reader():
        seen["value"] = memoized(("in_flight",), slow_read)

    async def run():
        async with _scope():
            hidden = without_request_memo() if nested else contextlib.nullcontext()
            inner = operation_memo() if nested else contextlib.nullcontext()
            with hidden, inner:
                worker = threading.Thread(target=contextvars.copy_context().run, args=(reader,))
                worker.start()
                assert started.wait(timeout=5)
                note_cursor_execute(
                    SimpleNamespace(info={}), None, "UPDATE users SET name = 'after' WHERE id = 'u1'", {}, None, False
                )
                resume.set()
                worker.join(timeout=5)
                assert seen["value"] == "before the write"
                assert memoized(("in_flight",), lambda: "after the write") == "after the write"

    asyncio.run(run())
