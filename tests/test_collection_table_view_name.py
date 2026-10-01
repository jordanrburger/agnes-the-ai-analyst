from __future__ import annotations

import pytest

from src.registry_view_name import view_name_for_registry_row

POLICY_BY_NAME = "SELECT * EXCLUDE (secret) FROM sales WHERE list_contains($user_groups, unit)"


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _query(client, token: str, sql: str):
    return client.post("/api/query", json={"sql": sql}, headers=_auth(token))


@pytest.fixture
def collection_env(seeded_app, tmp_path):
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.ingest.tabular import ingest_tabular
    from src.repositories import file_corpora_repo, table_registry_repo
    from src.repositories.users import UserRepository
    from tests.conftest import grant_table_via_package

    corpus_id = file_corpora_repo().create(name="Sales col", slug="sales-col", description=None, created_by="analyst1")
    csv_path = tmp_path / "upload" / "sales.csv"
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    csv_path.write_text("id,unit,secret,amount\n1,TeamA,s1,100\n2,TeamA,s2,150\n3,TeamB,s3,300\n")
    table_id = ingest_tabular(
        corpus_id, "cf_abcdef12", str(csv_path), "csv", filename="sales.csv", registered_by="analyst1"
    )
    row = table_registry_repo().get(table_id)
    assert row["name"] == "sales"
    assert table_id != "sales"

    conn = get_system_db()
    try:
        users = UserRepository(conn)
        users.create(id="u_granted", email="granted@example.com", name="Granted")
        users.create(id="u_other", email="other@example.com", name="Other")
        grant_table_via_package(conn, table_id, "u_granted", group_name="TeamA")
    finally:
        conn.close()

    return {
        **seeded_app,
        "table_id": table_id,
        "corpus_id": corpus_id,
        "granted_token": create_access_token("u_granted", "granted@example.com"),
        "other_token": create_access_token("u_other", "other@example.com"),
    }


def test_view_name_is_the_registry_id_for_a_collection_row():
    row = {"id": "collection_c_sales_abc", "name": "sales", "source_type": "collection"}
    assert view_name_for_registry_row(row) == "collection_c_sales_abc"


def test_view_name_is_the_registry_name_for_every_other_row():
    row = {"id": "tbl_orders", "name": "orders", "source_type": "keboola"}
    assert view_name_for_registry_row(row) == "orders"


def test_granted_non_admin_can_query_collection_table_by_view_name(collection_env):
    r = _query(
        collection_env["client"], collection_env["granted_token"], f"SELECT count(*) FROM {collection_env['table_id']}"
    )
    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [[3]]


def test_ungranted_non_admin_is_still_refused_collection_table(collection_env):
    r = _query(
        collection_env["client"], collection_env["other_token"], f"SELECT count(*) FROM {collection_env['table_id']}"
    )
    assert r.status_code == 403, r.text


def test_owner_of_the_upload_can_query_it(collection_env):
    r = _query(
        collection_env["client"], collection_env["analyst_token"], f"SELECT count(*) FROM {collection_env['table_id']}"
    )
    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [[3]]


def test_collection_registry_name_does_not_open_an_ungranted_view_of_the_same_name(
    collection_env, mock_extract_factory
):
    from src.db import get_system_db
    from src.orchestrator import SyncOrchestrator
    from src.repositories.table_registry import TableRegistryRepository

    mock_extract_factory(
        "keboola",
        [{"name": "sales", "data": [{"id": "99", "unit": "Other", "secret": "x", "amount": "1"}]}],
    )
    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id="tbl_sales_keboola", name="sales", source_type="keboola", query_mode="local"
        )
    finally:
        conn.close()
    SyncOrchestrator(analytics_db_path=collection_env["env"]["analytics_db"]).rebuild()
    r = _query(collection_env["client"], collection_env["granted_token"], "SELECT count(*) FROM sales")
    assert r.status_code == 403, r.text


def _attach_policy(env, policy_sql: str):
    from src.db import get_system_db
    from src.repositories import table_registry_repo
    from src.repositories.table_registry import TableRegistryRepository

    row = table_registry_repo().get(env["table_id"])
    conn = get_system_db()
    try:
        repo = TableRegistryRepository(conn)
        repo.register(
            id=row["id"],
            name=row["name"],
            source_type=row["source_type"],
            bucket=row["bucket"],
            source_table=row["source_table"],
            query_mode="local",
            server_only=True,
        )
        repo.set_access_policy(row["id"], sql=policy_sql, note="unit filter", updated_by="admin")
    finally:
        conn.close()


@pytest.mark.parametrize("by", ["name", "view"])
def test_policy_on_collection_table_applies_on_query(collection_env, monkeypatch, by):
    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    policy = (
        POLICY_BY_NAME if by == "name" else POLICY_BY_NAME.replace("FROM sales", f"FROM {collection_env['table_id']}")
    )
    _attach_policy(collection_env, policy)
    r = _query(collection_env["client"], collection_env["granted_token"], f"SELECT * FROM {collection_env['table_id']}")
    assert r.status_code == 200, r.text
    body = r.json()
    assert "secret" not in body["columns"]
    assert body["row_count"] == 2


@pytest.mark.parametrize("by", ["name", "view"])
def test_effective_schema_of_collection_table_hides_policy_excluded_column(collection_env, monkeypatch, by):
    from src.access_policy import effective_schema

    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    policy = (
        POLICY_BY_NAME if by == "name" else POLICY_BY_NAME.replace("FROM sales", f"FROM {collection_env['table_id']}")
    )
    _attach_policy(collection_env, policy)
    columns = effective_schema(collection_env["table_id"], {"id": "u_granted", "email": "granted@example.com"})
    by_name = {c["name"]: c for c in columns}
    assert by_name["secret"]["hidden"] is True
    assert by_name["amount"]["hidden"] is False


def test_policy_on_collection_table_applies_on_v2_schema(collection_env, monkeypatch):
    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    _attach_policy(collection_env, POLICY_BY_NAME)
    r = collection_env["client"].get(
        f"/api/v2/schema/{collection_env['table_id']}", headers=_auth(collection_env["granted_token"])
    )
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("by", ["name", "view"])
def test_policy_on_collection_table_applies_on_v2_scan(collection_env, monkeypatch, by):
    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    policy = (
        POLICY_BY_NAME if by == "name" else POLICY_BY_NAME.replace("FROM sales", f"FROM {collection_env['table_id']}")
    )
    _attach_policy(collection_env, policy)
    r = collection_env["client"].post(
        "/api/v2/scan",
        json={"table_id": collection_env["table_id"], "limit": 100},
        headers=_auth(collection_env["granted_token"]),
    )
    assert r.status_code == 200, r.text


@pytest.mark.parametrize("by", ["name", "view"])
def test_policy_save_accepts_registry_name_or_view_name(collection_env, monkeypatch, by):
    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    from src.repositories import table_registry_repo

    row = table_registry_repo().get(collection_env["table_id"])
    c = collection_env["client"]
    token = collection_env["admin_token"]
    r = c.put(
        f"/api/admin/registry/{row['id']}",
        json={"server_only": True},
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text
    target = row["name"] if by == "name" else row["id"]
    r = c.put(
        f"/api/admin/registry/{row['id']}",
        json={
            "access_policy_sql": f"SELECT * EXCLUDE (secret) FROM {target} WHERE list_contains($user_groups, unit)",
            "access_policy_note": "unit filter",
        },
        headers=_auth(token),
    )
    assert r.status_code == 200, r.text


def test_semantic_binder_resolves_a_collection_table_to_its_view_name(collection_env):
    from src.semantic.projection import _table_binder

    binder = _table_binder()
    assert binder is not None
    bucket = collection_env["corpus_id"]
    assert binder(f"{bucket}.{collection_env['table_id']}") == collection_env["table_id"]


def _policy_body(env, by: str) -> str:
    target = "sales" if by == "name" else env["table_id"]
    return f"SELECT * EXCLUDE (secret) FROM {target} WHERE list_contains($user_groups, unit)"


def _register_other_source_sales(env, mock_extract_factory):
    from src.db import get_system_db
    from src.orchestrator import SyncOrchestrator
    from src.repositories.table_registry import TableRegistryRepository

    mock_extract_factory(
        "keboola",
        [{"name": "sales", "data": [{"id": "99", "unit": "TeamA", "secret": "x", "amount": "1"}]}],
    )
    conn = get_system_db()
    try:
        TableRegistryRepository(conn).register(
            id="tbl_sales_keboola", name="sales", source_type="keboola", query_mode="local"
        )
    finally:
        conn.close()
    SyncOrchestrator(analytics_db_path=env["env"]["analytics_db"]).rebuild()


@pytest.mark.parametrize("other_source", [False, True])
@pytest.mark.parametrize("by", ["name", "view"])
def test_single_persona_preview_of_collection_table(
    collection_env, mock_extract_factory, monkeypatch, by, other_source
):
    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    if other_source:
        _register_other_source_sales(collection_env, mock_extract_factory)
    r = collection_env["client"].post(
        f"/api/admin/registry/{collection_env['table_id']}/policy/preview",
        json={"sql": _policy_body(collection_env, by), "as_groups": ["TeamA"]},
        headers=_auth(collection_env["admin_token"]),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rows_total"] == 3
    assert body["rows_visible"] == 2
    assert "secret" not in body["columns"]


@pytest.mark.parametrize("other_source", [False, True])
@pytest.mark.parametrize("by", ["name", "view"])
def test_all_groups_preview_of_collection_table(collection_env, mock_extract_factory, monkeypatch, by, other_source):
    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    if other_source:
        _register_other_source_sales(collection_env, mock_extract_factory)
    r = collection_env["client"].post(
        f"/api/admin/registry/{collection_env['table_id']}/policy/preview-groups",
        json={"sql": _policy_body(collection_env, by)},
        headers=_auth(collection_env["admin_token"]),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rows_total"] == 3
    by_group = {g["group"]: g for g in body["groups"]}
    assert by_group["TeamA"]["error"] is None
    assert by_group["TeamA"]["rows_visible"] == 2


@pytest.mark.parametrize("other_source", [False, True])
@pytest.mark.parametrize("by", ["name", "view"])
def test_matrix_preview_of_collection_table(collection_env, mock_extract_factory, monkeypatch, by, other_source):
    monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    if other_source:
        _register_other_source_sales(collection_env, mock_extract_factory)
    r = collection_env["client"].post(
        f"/api/admin/registry/{collection_env['table_id']}/policy/preview-matrix",
        json={"sql": _policy_body(collection_env, by), "personas": "policy_groups"},
        headers=_auth(collection_env["admin_token"]),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["rows_total"] == 3
    assert body["personas"]


def _relation(body: str):
    from src.access_policy import PoliciedRelation

    return PoliciedRelation(
        relation_sql=body,
        params={},
        policied=True,
        table_id="coll_t",
        name="sales",
        view_name="coll_t",
    )


@pytest.mark.parametrize("alias", ["sales", "coll_t"])
def test_wrapper_does_not_redefine_a_cte_the_body_already_defines(alias):
    import duckdb

    from src.access_policy import policied_from_sql

    body = f'WITH "{alias}" AS (SELECT 1 AS a) SELECT * FROM "{alias}"'
    wrapped = policied_from_sql(_relation(body), table_name="sales", source_sql='"coll_t"')
    assert wrapped.count(f'"{alias}" AS') == 1
    conn = duckdb.connect()
    conn.execute("CREATE TABLE coll_t AS SELECT 5 AS a")
    assert conn.execute(f"SELECT * FROM {wrapped}").fetchall() == [(1,)]


def test_wrapper_skips_every_injected_cte_when_the_body_defines_both():
    import duckdb

    from src.access_policy import policied_from_sql

    body = 'WITH "sales" AS (SELECT 1 AS a), "coll_t" AS (SELECT 2 AS a) SELECT * FROM sales'
    wrapped = policied_from_sql(_relation(body), table_name="sales", source_sql='"coll_t"')
    conn = duckdb.connect()
    assert conn.execute(f"SELECT * FROM {wrapped}").fetchall() == [(1,)]


@pytest.mark.parametrize("alias", ["sales", "coll_t"])
def test_validation_refuses_a_cte_named_like_the_table(alias):
    from src.access_policy_validate import PolicyValidationError, validate_policy_sql

    with pytest.raises(PolicyValidationError) as exc:
        validate_policy_sql(
            f"WITH {alias} AS (SELECT * FROM coll_t) SELECT * FROM {alias}",
            table_id="coll_t",
            table_name="sales",
            mapping_table_names=set(),
            for_remote=False,
            view_name="coll_t",
        )
    assert exc.value.reason == "policy_cte_shadows_table"


def test_validation_still_accepts_an_unrelated_cte():
    from src.access_policy_validate import validate_policy_sql

    validate_policy_sql(
        "WITH recent AS (SELECT * FROM sales) SELECT * FROM recent",
        table_id="coll_t",
        table_name="sales",
        mapping_table_names=set(),
        for_remote=False,
        view_name="coll_t",
    )
