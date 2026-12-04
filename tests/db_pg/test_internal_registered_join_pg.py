from __future__ import annotations

import duckdb
import pytest
import sqlalchemy as sa

from connectors.internal.registry import (
    USAGE_PACKAGE_SLUG,
    ensure_internal_package_seeded,
    ensure_internal_tables_registered,
)
from src.repositories import (
    audit_repo,
    data_packages_repo,
    resource_grants_repo,
    table_registry_repo,
    user_group_members_repo,
    user_groups_repo,
)

ANALYST_ID = "analyst1"
OTHER_ID = "colleague1"
USAGE = [
    {"email": "ANALYST@test.com", "tokens": "10"},
    {"email": "colleague@test.com", "tokens": "20"},
]
JOIN_SQL = (
    "SELECT s.session_id, c.tokens FROM agnes_sessions_everyone s "
    "JOIN ai_usage c ON lower(c.email) = lower(s.username) "
    "WHERE s.started_at >= now() - INTERVAL 7 DAY ORDER BY 1"
)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _post(app, sql: str, token_key: str = "analyst_token", **extra):
    return app["client"].post("/api/query", json={"sql": sql, **extra}, headers=_auth(app[token_key]))


@pytest.fixture
def joined(seeded_app_both, monkeypatch):
    from app import switches
    from src.orchestrator import SyncOrchestrator
    from tests.conftest import create_mock_extract, grant_table_via_package

    real = switches.switch_value
    monkeypatch.setattr(
        switches, "switch_value", lambda name: True if name == "usage_visible_to_everyone" else real(name)
    )
    ensure_internal_package_seeded(newly_registered=ensure_internal_tables_registered())
    pkg = data_packages_repo().get_by_slug(USAGE_PACKAGE_SLUG)
    grp = user_groups_repo().create(name="usage-join-testers", description="test", created_by="test")
    user_group_members_repo().add_member(ANALYST_ID, grp["id"], source="admin", added_by="test")
    resource_grants_repo().create(
        group_id=grp["id"], resource_type="data_package", resource_id=pkg["id"], assigned_by="test"
    )

    data_dir = seeded_app_both["data_dir"]
    names = ("ai_usage", "ai_usage_policied", "ai_usage_ungranted")
    create_mock_extract(data_dir / "extracts", "keboola", [{"name": name, "data": USAGE} for name in names])
    SyncOrchestrator(analytics_db_path=str(data_dir / "analytics" / "server.duckdb")).rebuild()
    registry = table_registry_repo()
    for name in names:
        registry.register(id=name, name=name, source_type="keboola", query_mode="local", server_only=True)
    registry.set_access_policy("ai_usage_policied", sql="SELECT * FROM ai_usage_policied", note=None, updated_by="t")
    grant_table_via_package(None, "ai_usage", ANALYST_ID)
    grant_table_via_package(None, "ai_usage_policied", ANALYST_ID)
    return seeded_app_both


def _seed_sessions() -> None:
    from src.db_pg import get_engine

    sessions = [
        ("s-an-new", "analyst@test.com", ANALYST_ID, 1),
        ("s-an-old", "analyst@test.com", ANALYST_ID, 30),
        ("s-co-new", "colleague@test.com", OTHER_ID, 2),
        ("s-co-private", "colleague@test.com", OTHER_ID, 1),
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
                "INSERT INTO private_client_sessions (client_session_id, user_id, marked_at) VALUES (:s, :u, now())"
            ),
            {"s": "s-co-private", "u": OTHER_ID},
        )


@pytest.mark.pg_only
def test_built_in_table_joins_a_registered_table_for_a_non_admin(joined):
    _seed_sessions()

    result = _post(joined, JOIN_SQL)
    planned = _post(joined, JOIN_SQL, dry_run=True)

    assert result.status_code == 200, result.text
    assert result.json()["rows"] == [["s-an-new", "10"], ["s-co-new", "20"]]
    assert result.json()["row_scope"]["policied_tables"] == ["agnes_sessions_everyone"]
    assert planned.status_code == 200, planned.text
    assert planned.json()["row_scope"] == result.json()["row_scope"]
    audited, _ = audit_repo().query(action="query.internal", limit=5)
    assert audited[0]["resource"] == "table:agnes_sessions_everyone,ai_usage"
    assert audited[0]["params"]["registered_tables"] == ["ai_usage"]


@pytest.mark.pg_only
def test_registered_tables_the_join_may_not_read_are_refused(joined, monkeypatch):
    from connectors.internal import access

    _seed_sessions()
    policied = _post(joined, JOIN_SQL.replace("ai_usage c", "ai_usage_policied c"))
    ungranted = _post(joined, JOIN_SQL.replace("ai_usage c", "ai_usage_ungranted c"))
    source_path = _post(joined, "SELECT * FROM agnes_sessions_everyone s JOIN bq.proj.ds.t c ON c.x = s.username")
    monkeypatch.setattr(access, "_PG_MATERIALIZE_ROW_CAP", 1)
    narrowed = JOIN_SQL.replace(" ORDER BY", " AND s.username = 'analyst@test.com' ORDER BY")
    over_cap = _post(joined, narrowed)
    over_cap_planned = _post(joined, narrowed, dry_run=True)

    assert policied.status_code == 400, policied.text
    assert "access policy" in policied.json()["detail"]
    assert ungranted.status_code == 403, ungranted.text
    assert source_path.status_code == 400, source_path.text
    assert "`bq.*`" in source_path.json()["detail"]
    assert over_cap.status_code == 400, over_cap.text
    assert "'ai_usage' holds more than 1 rows" in over_cap.json()["detail"]
    assert over_cap_planned.status_code == 400, over_cap_planned.text


@pytest.mark.pg_only
def test_file_functions_and_attach_fail_inside_a_joined_query(joined):
    from connectors.internal import access
    from src.db import get_analytics_db_readonly

    _seed_sessions()
    parquet = str(next((joined["data_dir"] / "extracts" / "keboola" / "data").glob("ai_usage.parquet")))
    analytics = get_analytics_db_readonly(attach_remote=False)
    try:
        for reader in ("read_parquet", "read_csv", "read_text"):
            with pytest.raises(duckdb.PermissionException):
                access.execute_internal_query(
                    system_db_path="",
                    user={"id": ANALYST_ID, "email": "analyst@test.com"},
                    is_admin=False,
                    sql=f"SELECT * FROM agnes_sessions_everyone s, ai_usage c, {reader}('{parquet}') f",
                    shared_tables=frozenset({"agnes_sessions_everyone"}),
                    registered_tables=("ai_usage",),
                    registered_source=analytics,
                )
        conn, close = access._materialized_internal_duckdb(
            ["agnes_sessions_everyone"],
            {"agnes_sessions_everyone": ""},
            registered_tables=("ai_usage",),
            registered_source=analytics,
        )
        try:
            assert conn.execute("SELECT count(*) FROM ai_usage").fetchone() == (2,)
            for statement in (f"ATTACH '{parquet}.duckdb' AS other", "SET enable_external_access = true"):
                with pytest.raises(duckdb.Error):
                    conn.execute(statement)
        finally:
            close()
    finally:
        analytics.close()


def test_duckdb_backend_keeps_refusing_the_join(joined, state_backend):
    result = _post(
        joined,
        "SELECT count(*) FROM agnes_sessions s JOIN ai_usage c ON lower(c.email) = lower(s.username)",
        token_key="admin_token",
    )

    if state_backend == "duckdb":
        assert result.status_code == 400, result.text
        assert "Postgres" in result.json()["detail"]
    else:
        assert result.status_code == 200, result.text
