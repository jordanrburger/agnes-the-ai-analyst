"""Parity test for the internal-table SQL query feature across both backends.

``agnes query "SELECT … FROM agnes_telemetry"`` runs arbitrary analyst DuckDB
SQL against Agnes's own internal tables (usage_events / audit_log /
usage_session_summary), scoped per-caller by RBAC. It executes in DuckDB; on a
Postgres instance the rows live in PG, so `execute_internal_query` now runs the
query in an in-memory DuckDB with the PG database ATTACHed (postgres extension)
and points the agnes_* CTEs at the attached tables — identical behaviour on both
backends.

These tests assert the SAME query returns the SAME result on DuckDB AND Postgres
(the parity goal), plus that the RBAC scoping + non-admin denylist + the PG
attach-catalog guard hold on both.
"""

from __future__ import annotations

import json

import pytest


@pytest.fixture
def _env(state_backend, tmp_path, monkeypatch):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for sub in ("extracts", "analytics", "state", "notifications"):
        (tmp_path / sub).mkdir(exist_ok=True)
    if state_backend == "duckdb":
        from src.db import close_system_db, get_system_db

        close_system_db()
        get_system_db()
    return state_backend


def _seed_events():
    """2 telemetry events for user 'ua', 1 for 'ub', through the factory."""
    from src.repositories import usage_repo

    repo = usage_repo()
    repo.emit_server_event(event_type="tool.call", user_id="ua", username="a", props={})
    repo.emit_server_event(event_type="tool.call", user_id="ua", username="a", props={})
    repo.emit_server_event(event_type="tool.call", user_id="ub", username="b", props={})


def test_non_admin_query_scoped_to_own_rows_both_backends(_env):
    from connectors.internal.access import execute_internal_query

    _seed_events()
    cols, rows, _ = execute_internal_query(
        system_db_path="",
        user={"id": "ua", "email": "a@example.com"},
        is_admin=False,
        sql="SELECT COUNT(*) AS n FROM agnes_telemetry",
        limit=100,
    )
    assert rows[0][0] == 2, (
        f"[{_env}] non-admin should see only their own 2 events, got {rows} "
        f"(empty would mean the query ran against the wrong backend)"
    )


def test_admin_query_sees_all_rows_both_backends(_env):
    from connectors.internal.access import execute_internal_query

    _seed_events()
    cols, rows, _ = execute_internal_query(
        system_db_path="",
        user={"id": "admin", "email": "admin@example.com"},
        is_admin=True,
        sql="SELECT COUNT(*) AS n FROM agnes_telemetry",
        limit=100,
    )
    assert rows[0][0] == 3, f"[{_env}] admin (unscoped) should see all 3 events, got {rows}"


def test_non_admin_cannot_reference_base_table_both_backends(_env):
    from connectors.internal.access import InternalAccessError, execute_internal_query

    _seed_events()
    with pytest.raises(InternalAccessError):
        execute_internal_query(
            system_db_path="",
            user={"id": "ua", "email": "a@example.com"},
            is_admin=False,
            # references the agnes_* alias (so it passes find_internal_refs) AND
            # the sensitive base table `users` → denylist must reject.
            sql="SELECT * FROM agnes_telemetry WHERE user_id IN (SELECT id FROM users)",
            limit=100,
        )


def test_cte_shadow_cannot_escape_rbac_both_backends(_env):
    """A non-admin cannot widen their view by opening their own WITH clause
    that redefines an agnes_* alias to read the unfiltered base table — the
    base-table reference is caught by the denylist on both backends (and on PG
    the materialised table holds only the caller's rows anyway)."""
    from connectors.internal.access import InternalAccessError, execute_internal_query

    _seed_events()
    with pytest.raises(InternalAccessError):
        execute_internal_query(
            system_db_path="",
            user={"id": "ua", "email": "a@example.com"},
            is_admin=False,
            sql=("WITH agnes_telemetry AS (SELECT * FROM usage_events) SELECT COUNT(*) AS n FROM agnes_telemetry"),
            limit=100,
        )


@pytest.mark.pg_only
def test_postgres_tvf_is_unavailable_pg(_env):
    """PG-only: the DuckDB ``postgres`` extension is NOT loaded on the query
    handle (we materialise instead of ATTACHing), so ``postgres_query`` &
    friends — which would otherwise bypass RBAC by reaching PG directly with a
    string-literal catalog arg — simply don't exist. The query fails rather
    than leaking.

    Restricted to the PG backend via an in-body skip rather than a
    ``@parametrize("state_backend", ["pg"], indirect=True)`` marker: re-parametrizing
    a name already supplied by the parametrized ``state_backend`` fixture is a
    duplicate-parametrization collection error under newer pytest."""
    from connectors.internal.access import execute_internal_query

    _seed_events()
    with pytest.raises(Exception):  # noqa: B017 — DuckDB Catalog/Binder error
        execute_internal_query(
            system_db_path="",
            user={"id": "admin", "email": "admin@example.com"},
            is_admin=True,
            sql=(
                "SELECT * FROM agnes_telemetry WHERE user_id IN "
                "(SELECT user_id FROM postgres_query('x', 'SELECT user_id FROM usage_events'))"
            ),
            limit=100,
        )


def test_heterogeneous_json_params_materialize_and_stay_queryable_both_backends(_env):
    """Issue #1310: a JSON/JSONB column with mixed row shapes (one dict, one
    list, one scalar, one NULL) must not break the materialize-into-DuckDB
    step that backs a non-admin internal query (and every PG-backend
    internal query, admin or not).

    Pre-fix, ``CREATE TABLE AS SELECT`` over the raw column let DuckDB infer
    a type per result set — a ``STRUCT`` for uniformly-shaped dict rows,
    otherwise a best-effort ``VARCHAR`` holding Python's ``repr()`` of the
    value (single-quoted — not valid JSON). Either way ``agnes_audit`` came
    out unqueryable as JSON, and which failure mode hit depended on which
    rows happened to land in a given caller's RBAC-filtered batch. The fix
    casts every JSON/JSONB column to text in the source SELECT, so the
    materialized column is always a deterministic, genuinely-JSON VARCHAR.
    """
    from connectors.internal.access import execute_internal_query
    from src.repositories import audit_repo

    repo = audit_repo()
    repo.log(user_id="ua", action="shape.dict", params={"tool": "Read", "count": 1})
    repo.log(user_id="ua", action="shape.list", params=["a", "b", "c"])
    repo.log(user_id="ua", action="shape.scalar", params="a-plain-string")
    repo.log(user_id="ua", action="shape.null", params=None)
    # A different user's row must never leak into 'ua's RBAC-scoped batch —
    # also keeps the source table a realistic shared physical table rather
    # than a single-user toy.
    repo.log(user_id="ub", action="shape.other_user", params={"other": True})

    cols, rows, _truncated = execute_internal_query(
        system_db_path="",
        user={"id": "ua", "email": "a@example.com"},
        is_admin=False,
        sql="SELECT action, params FROM agnes_audit",
        limit=100,
    )
    by_action = {r[0]: r[1] for r in rows}
    assert set(by_action) == {"shape.dict", "shape.list", "shape.scalar", "shape.null"}, (
        f"[{_env}] materialization must succeed and scope to user 'ua': {rows}"
    )

    # Queryable AS TEXT: every non-null value round-trips through
    # json.loads() as valid JSON — the pre-fix VARCHAR fallback held
    # Python's repr() (single-quoted), which does not.
    assert json.loads(by_action["shape.dict"]) == {"tool": "Read", "count": 1}
    assert json.loads(by_action["shape.list"]) == ["a", "b", "c"]
    assert json.loads(by_action["shape.scalar"]) == "a-plain-string"
    assert by_action["shape.null"] is None

    # A second query using DuckDB's own JSON functions proves `params` is
    # genuinely queryable as JSON, not merely round-trippable via Python's
    # json module.
    _cols2, rows2, _ = execute_internal_query(
        system_db_path="",
        user={"id": "ua", "email": "a@example.com"},
        is_admin=False,
        sql="SELECT json_extract_string(params, '$.tool') AS tool FROM agnes_audit WHERE action = 'shape.dict'",
        limit=10,
    )
    assert rows2[0][0] == "Read", f"[{_env}] params must be queryable JSON text: {rows2}"


def test_empty_builtin_table_copy_keeps_column_types_both_backends(_env):
    from connectors.internal.access import execute_internal_query

    cols, rows, _ = execute_internal_query(
        system_db_path="",
        user={"id": "nobody", "email": "nobody@example.com"},
        is_admin=False,
        sql="SELECT date_trunc('day', timestamp) AS d, lower(action) AS a, count(*) AS n FROM agnes_audit GROUP BY 1, 2",
        limit=100,
    )
    assert rows == [], f"[{_env}] a caller with no rows gets an empty result, got {rows}"

    if _env == "pg":
        _cols, rows, _ = execute_internal_query(
            system_db_path="",
            user={"id": "admin", "email": "admin@example.com"},
            is_admin=True,
            sql="SELECT date_trunc('day', created_at) AS d, sum(cost_usd) AS c FROM agnes_llm_calls GROUP BY 1",
            limit=100,
        )
        assert rows == [], f"[{_env}] an empty numeric and timestamp copy stays aggregatable, got {rows}"


def test_schema_drift_between_model_and_physical_table_degrades_not_breaks(_env):
    """The JSON→text projection must follow the PHYSICAL table's columns,
    with the model metadata only choosing which of them get the cast
    (Devin review on #1331). A one-sided drift between the model and the
    physical schema — a column added on one side only, or a system.duckdb
    that hasn't finished migrating — must keep internal queries behaving
    like ``SELECT *`` did (extra columns show up, missing columns are
    simply absent), never raise a Binder error naming a column the analyst
    never referenced."""
    if _env != "duckdb":
        pytest.skip("drift is simulated by ALTERing the DuckDB system table directly")

    from connectors.internal.access import execute_internal_query
    from src.db import get_system_db
    from src.repositories import audit_repo

    repo = audit_repo()
    repo.log(user_id="ua", action="drift.row", params={"k": 1})

    db = get_system_db()
    # Physical table AHEAD of the model: a column the model doesn't know.
    # (A model-derived projection would silently drop it from the
    # materialized table, making this SELECT a Binder error.)
    db.execute("ALTER TABLE audit_log ADD COLUMN drift_extra VARCHAR DEFAULT 'x'")

    cols, rows, _ = execute_internal_query(
        system_db_path="",
        user={"id": "ua", "email": "a@example.com"},
        is_admin=False,
        sql="SELECT action, params, drift_extra FROM agnes_audit",
        limit=10,
    )
    assert rows[0][0] == "drift.row", f"[{_env}] drifted table must stay queryable: {rows}"
    # The known JSON column still gets the deterministic text cast…
    assert json.loads(rows[0][1]) == {"k": 1}
    # …and the model-unknown physical column flows through like SELECT *.
    assert rows[0][2] == "x"

    # Physical table BEHIND the model (the direction that used to raise a
    # Binder error naming a column the analyst never referenced): DuckDB's
    # dependency tracking refuses ALTER ... DROP COLUMN on the live table,
    # so assert the mechanism directly — the projection is built from the
    # physical column list, so a model-declared column the physical table
    # lacks structurally cannot appear in it.
    from connectors.internal.access import _select_list_with_json_as_text

    proj = _select_list_with_json_as_text("audit_log", ["id", "user_id", "action", "params"])
    assert "params_before" not in proj
    assert 'CAST("params" AS VARCHAR) AS "params"' in proj


def test_batched_copy_matches_a_single_frame_copy_pg(_env, monkeypatch):
    if _env != "pg":
        pytest.skip("the batched copy is the Postgres path")
    import pandas as pd

    import connectors.internal.access as access
    from src.db_pg import get_engine
    from src.duckdb_conn import _open_duckdb

    source = """
        SELECT * FROM (VALUES
            (1, 1, 'a', NULL::bigint, 1.50::numeric, ARRAY['x'], true, NULL::boolean, TIMESTAMPTZ '2026-01-01 10:00+00', 'NaN'::float8),
            (2, 2, 'b', NULL, 12.345, ARRAY[]::text[], NULL, NULL, NULL, NULL),
            (3, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL),
            (4, NULL, NULL, NULL, NULL, NULL, NULL, NULL, NULL, 'NaN'),
            (5, 7, 'c', NULL, 1000, ARRAY['y', 'z'], false, NULL, TIMESTAMPTZ '2026-01-02 10:00+00', NULL)
        ) AS source(id, nullable_int, label, empty_int, amount, tags, flag, empty_flag, at, only_nan)
    """

    def snapshot(conn, name):
        columns = conn.execute(f"DESCRIBE {name}").fetchall()
        return [column[:2] for column in columns], conn.execute(f"SELECT * FROM {name} ORDER BY id").fetchall()

    with get_engine().connect() as pg:
        reference = _open_duckdb(":memory:")
        rows = pg.exec_driver_sql(source).mappings().all()
        reference.register("frame", pd.DataFrame(list(rows)))
        reference.execute(
            "CREATE TABLE copied AS SELECT * REPLACE "
            "(CAST(empty_int AS BIGINT) AS empty_int, CAST(empty_flag AS BOOLEAN) AS empty_flag) FROM frame"
        )

        table = access.INTERNAL_TABLES_BY_ID["agnes_audit"]
        local = access._local_table(table)
        for batch_rows, batch_bytes in ((2, 10**9), (1, 10**9), (1000, 1), (1000, 10**9)):
            monkeypatch.setattr(access, "_PG_COPY_BATCH_ROWS", batch_rows)
            monkeypatch.setattr(access, "_PG_COPY_BATCH_BYTES", batch_bytes)
            batched = _open_duckdb(":memory:")
            access._copy_rows_from_pg(pg, batched, table, source)
            assert snapshot(batched, local) == snapshot(reference, "copied"), (batch_rows, batch_bytes)


def test_busy_internal_copy_is_refused_and_frees_its_slot_pg(_env, monkeypatch):
    if _env != "pg":
        pytest.skip("the copy slots guard the Postgres path")
    import connectors.internal.access as access

    slots = access._InternalCopySlots()
    monkeypatch.setattr(access, "_internal_copy_slots", slots)
    settings = {"internal_max_concurrent": 1, "internal_queue_timeout_s": 0.05}
    monkeypatch.setattr(access, "_positive_query_setting", lambda key, default, kind: settings.get(key, default))
    query = {
        "system_db_path": "unused",
        "user": {"id": "admin"},
        "is_admin": True,
        "sql": "SELECT count(*) FROM agnes_audit",
        "limit": 1,
    }

    slots.acquire()
    with pytest.raises(access.InternalQueryBusy):
        access.execute_internal_query(**query)
    slots.release()

    assert access.execute_internal_query(**query)[1] == [(0,)]
    slots.acquire()
    slots.release()


def test_database_error_while_copying_is_an_access_error_and_frees_its_slot_pg(_env, monkeypatch):
    if _env != "pg":
        pytest.skip("the copy reads from Postgres only on the Postgres backend")
    from connectors.internal import access
    from src.db_pg import get_engine

    slots = access._InternalCopySlots()
    monkeypatch.setattr(access, "_internal_copy_slots", slots)
    with get_engine().begin() as pg:
        pg.exec_driver_sql(f'DROP TABLE "{access.INTERNAL_TABLES_BY_ID["agnes_audit"].source_table}" CASCADE')

    with pytest.raises(access.InternalAccessError):
        access.execute_internal_query(
            system_db_path="",
            user={"id": "ua", "email": "a@example.com"},
            is_admin=False,
            sql="SELECT COUNT(*) FROM agnes_audit",
            limit=1,
        )
    assert slots._active == 0


def test_table_over_the_row_cap_is_refused_and_frees_its_slot_pg(_env, monkeypatch):
    if _env != "pg":
        pytest.skip("the row cap guards the Postgres copy")
    from connectors.internal import access
    from src.repositories import audit_repo

    slots = access._InternalCopySlots()
    monkeypatch.setattr(access, "_internal_copy_slots", slots)
    settings = {"internal_max_concurrent": 1, "internal_queue_timeout_s": 0.05}
    monkeypatch.setattr(access, "_positive_query_setting", lambda key, default, kind: settings.get(key, default))
    monkeypatch.setattr(access, "_PG_MATERIALIZE_ROW_CAP", 3)
    query = {
        "system_db_path": "",
        "user": {"id": "admin"},
        "is_admin": True,
        "sql": "SELECT count(*) FROM agnes_audit",
        "limit": 1,
    }
    for index in range(3):
        audit_repo().log(user_id="ua", action=f"cap.row.{index}")

    assert access.execute_internal_query(**query)[1] == [(3,)]
    audit_repo().log(user_id="ua", action="cap.row.3")
    with pytest.raises(access.InternalAccessError, match="too many"):
        access.execute_internal_query(**query)
    slots.acquire()
    slots.release()


def _mark_private(conn, session_id, user_id):
    import sqlalchemy as sa

    conn.execute(
        sa.text(
            "INSERT INTO private_client_sessions (client_session_id, user_id, marked_at) VALUES (:s, :u, now()) "
            "ON CONFLICT DO NOTHING"
        ),
        {"s": session_id, "u": user_id},
    )


def _seed_sessions_by_age():
    import sqlalchemy as sa

    from src.db_pg import get_engine

    sessions = [
        ("s-a-new", "a", "ua", 1),
        ("s-a-old", "a", "ua", 30),
        ("s-b-new", "b", "ub", 1),
        ("s-b-new2", "b", "ub", 2),
        ("s-b-old", "b", "ub", 30),
        ("s-b-old2", "b", "ub", 40),
        ("s-b-private", "b", "ub", 1),
    ]
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_session_summary "
                "(session_file, session_id, username, user_id, processor_version, started_at) "
                "VALUES (:f, :s, :u, :uid, 1, now() - make_interval(days => :age))"
            ),
            [
                {"f": f"{uid}/{sid}.jsonl", "s": sid, "u": name, "uid": uid, "age": age}
                for sid, name, uid, age in sessions
            ],
        )
        conn.execute(
            sa.text(
                "INSERT INTO usage_events (id, session_id, session_file, username, user_id, event_type, source, "
                "occurred_at, processor_version) "
                "VALUES ('e-' || :s, :s, :f, :u, :uid, 'tool_use', 'builtin', now() - make_interval(days => :age), 1)"
            ),
            [
                {"f": f"{uid}/{sid}.jsonl", "s": sid, "u": name, "uid": uid, "age": age}
                for sid, name, uid, age in sessions
            ],
        )
        _mark_private(conn, "s-b-private", "ub")


def _everyone_query(sql, **extra):
    from connectors.internal.access import execute_internal_query

    return execute_internal_query(
        system_db_path="",
        user={"id": "ua", "email": "a@example.com"},
        is_admin=False,
        sql=sql,
        limit=100,
        shared_tables=frozenset({"agnes_sessions_everyone", "agnes_telemetry_everyone"}),
        **extra,
    )[1]


@pytest.mark.pg_only
def test_filter_lets_a_query_over_the_row_cap_read_only_matching_rows_pg(_env, monkeypatch):
    from connectors.internal import access

    _seed_sessions_by_age()
    monkeypatch.setattr(access, "_PG_MATERIALIZE_ROW_CAP", 4)

    week = "SELECT COUNT(*) FROM agnes_sessions_everyone WHERE started_at >= now() - INTERVAL 7 DAY"
    assert _everyone_query(week) == [(3,)]
    assert _everyone_query(week, plan_only=True) == []
    person = "SELECT session_id FROM agnes_sessions_everyone WHERE username = 'b' ORDER BY 1"
    assert _everyone_query(person) == [("s-b-new",), ("s-b-new2",), ("s-b-old",), ("s-b-old2",)]
    assert _everyone_query("SELECT * FROM agnes_sessions_everyone WHERE session_id = 's-b-private'") == []
    assert _everyone_query("SELECT COUNT(*) FROM agnes_sessions WHERE user_id = 'ub' OR username = 'b'") == [(0,)]
    for unfiltered in ("SELECT COUNT(*) FROM agnes_sessions_everyone", "SELECT 1 FROM agnes_sessions_everyone"):
        for plan_only in (False, True):
            with pytest.raises(access.InternalAccessError, match="time range on started_at"):
                _everyone_query(unfiltered, plan_only=plan_only)
    events = "SELECT COUNT(*) FROM agnes_telemetry_everyone WHERE occurred_at >= now() - INTERVAL 7 DAY"
    assert _everyone_query(events) == [(3,)]
    with pytest.raises(access.InternalAccessError, match="occurred_at"):
        _everyone_query("SELECT COUNT(*) FROM agnes_telemetry_everyone")


@pytest.mark.pg_only
def test_pushed_filters_leave_the_answer_unchanged_pg(_env):
    _seed_sessions_by_age()
    answers = {
        "SELECT session_id FROM agnes_sessions_everyone "
        "WHERE username = 'a' OR started_at < now() - INTERVAL 20 DAY ORDER BY 1": [
            ("s-a-new",),
            ("s-a-old",),
            ("s-b-old",),
            ("s-b-old2",),
        ],
        "SELECT session_id FROM agnes_sessions_everyone WHERE lower(username) = 'b' ORDER BY 1": [
            ("s-b-new",),
            ("s-b-new2",),
            ("s-b-old",),
            ("s-b-old2",),
        ],
        "SELECT e.session_id, s.session_id FROM agnes_sessions_everyone e "
        "LEFT JOIN agnes_sessions s ON s.session_id = e.session_id "
        "WHERE e.started_at >= now() - INTERVAL 7 DAY ORDER BY 1": [
            ("s-a-new", "s-a-new"),
            ("s-b-new", None),
            ("s-b-new2", None),
        ],
        "SELECT s.session_id, e.session_id FROM agnes_sessions s "
        "LEFT JOIN agnes_sessions_everyone e ON e.user_id = s.user_id AND e.username = 'b' ORDER BY 1": [
            ("s-a-new", None),
            ("s-a-old", None),
        ],
        "SELECT count(*) FROM agnes_sessions_everyone "
        "WHERE username IN ('a', 'b') AND started_at BETWEEN now() - INTERVAL 35 DAY AND now()": [(5,)],
        "SELECT (SELECT count(*) FROM agnes_sessions_everyone), count(*) FROM agnes_sessions_everyone "
        "WHERE username = 'b'": [(6, 4)],
        "SELECT count(*) FROM agnes_sessions_everyone WHERE username = 'b' AND primary_model LIKE 'claude%'": [(0,)],
    }
    assert {sql: _everyone_query(sql) for sql in answers} == answers


def _seed_events_by_age():
    import sqlalchemy as sa

    from src.db_pg import get_engine

    events = [
        ("s-a-new", "ua", 1, "alpha", False),
        ("s-b-new", "ub", 3, None, True),
        ("s-b-new", "ub", 20, None, False),
        ("s-b-new2", "ub", 30, None, False),
        ("s-b-new2", "ub", 36, None, False),
        ("s-b-new2", "ub", 40, "beta", False),
        ("s-b-old", "ub", 96, "alpha", True),
        ("s-b-old", "ub", 120, None, False),
        ("s-b-old", "ub", 144, None, False),
        ("s-b-old2", "ub", 240, "gamma", True),
        ("s-b-private", "ub", 2, "alpha", True),
    ]
    with get_engine().begin() as conn:
        conn.execute(
            sa.text(
                "INSERT INTO usage_events (id, session_id, session_file, username, user_id, event_type, source, "
                "skill_name, is_error, occurred_at, processor_version) "
                "VALUES (:id, :s, :f, :uid, :uid, 'skill', 'builtin', :skill, :error, "
                "now() - make_interval(hours => :age), 1)"
            ),
            [
                {
                    "id": f"t-{n}",
                    "s": sid,
                    "f": f"{uid}/{sid}.jsonl",
                    "uid": uid,
                    "age": age,
                    "skill": skill,
                    "error": error,
                }
                for n, (sid, uid, age, skill, error) in enumerate(events)
            ],
        )
        _mark_private(conn, "s-b-private", "ub")


@pytest.mark.pg_only
def test_null_checks_booleans_and_now_windows_keep_a_telemetry_query_under_the_cap_pg(_env, monkeypatch):
    from connectors.internal import access

    _seed_events_by_age()
    monkeypatch.setattr(access, "_PG_MATERIALIZE_ROW_CAP", 4)
    week = "occurred_at >= now() - INTERVAL 7 DAY"

    assert _everyone_query(
        "SELECT count(*) FROM agnes_telemetry_everyone WHERE occurred_at >= now() - INTERVAL 1 DAY"
    ) == [(3,)]
    assert _everyone_query(
        f"SELECT skill_name, count(*) FROM agnes_telemetry_everyone WHERE {week} AND skill_name IS NOT NULL "
        "GROUP BY 1 ORDER BY 1"
    ) == [("alpha", 2), ("beta", 1)]
    assert _everyone_query(f"SELECT count(*) FROM agnes_telemetry_everyone WHERE {week} AND is_error") == [(2,)]
    with pytest.raises(access.InternalAccessError, match="time range on occurred_at"):
        _everyone_query(f"SELECT count(*) FROM agnes_telemetry_everyone WHERE {week}")


@pytest.mark.pg_only
def test_null_checks_and_booleans_leave_the_answer_unchanged_pg(_env, monkeypatch):
    from connectors.internal import access

    _seed_sessions_by_age()
    _seed_events_by_age()
    answers = {
        "SELECT count(*) FROM agnes_telemetry_everyone WHERE skill_name IS NULL AND NOT is_error": [(11,)],
        "SELECT count(*) FROM agnes_telemetry_everyone WHERE is_error = FALSE AND skill_name IS NOT NULL": [(2,)],
        "SELECT count(*) FROM agnes_telemetry_everyone WHERE is_error IS NOT TRUE": [(13,)],
        "SELECT count(*) FROM agnes_telemetry_everyone WHERE is_error IS DISTINCT FROM TRUE OR skill_name = 'x'": [
            (13,)
        ],
        "SELECT s.session_id, count(e.skill_name) FROM agnes_sessions_everyone s "
        "LEFT JOIN agnes_telemetry_everyone e ON e.session_id = s.session_id AND e.skill_name IS NOT NULL "
        "WHERE e.skill_name IS NULL GROUP BY 1 ORDER BY 1": [("s-a-old", 0), ("s-b-new", 0)],
        "SELECT s.session_id, e.skill_name FROM agnes_sessions_everyone s "
        "LEFT JOIN agnes_telemetry_everyone e ON e.session_id = s.session_id "
        "WHERE e.is_error AND e.occurred_at >= now() - INTERVAL 1 DAY ORDER BY 1": [("s-b-new", None)],
    }
    pushed = {sql: _everyone_query(sql) for sql in answers}
    monkeypatch.setattr(access, "pushable_filters", lambda *args: {})
    assert pushed == answers == {sql: _everyone_query(sql) for sql in answers}
