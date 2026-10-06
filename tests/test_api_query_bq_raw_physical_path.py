from __future__ import annotations

import pytest


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _register(
    name: str, bucket: str, source_table: str, *, source_type: str = "bigquery", query_mode: str = "remote"
) -> str:
    from src.repositories import table_registry_repo

    row_id = f"{source_type}.{bucket}.{source_table}"
    table_registry_repo().register(
        id=row_id,
        name=name,
        source_type=source_type,
        bucket=bucket,
        source_table=source_table,
        query_mode=query_mode,
    )
    return row_id


def _grant(row_id: str, group: str) -> None:
    from src.db import get_system_db
    from tests.conftest import grant_table_via_package

    conn = get_system_db()
    try:
        grant_table_via_package(conn, row_id, "analyst1", group_name=group)
    finally:
        conn.close()


@pytest.fixture
def bq_env(seeded_app, monkeypatch):
    sent: list[str] = []

    def fake_dry_run(_bq, sql, **_kwargs):
        sent.append(sql)
        return 1024

    class _Projects:
        data = "test-data-prj"
        billing = "test-data-prj"

    class _Bq:
        projects = _Projects()

    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", fake_dry_run, raising=False)
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: _Bq(), raising=False)
    ue = _register("ue", "finance", "ue")
    _grant(ue, "raw-path-ue")
    secret = _register("payroll", "hr", "payroll")
    return {**seeded_app, "sent": sent, "ue": ue, "secret": secret}


def _post(env, sql: str, token_key: str = "analyst_token"):
    return env["client"].post("/api/query", json={"sql": sql}, headers=_auth(env[token_key]))


def _reason(r) -> str | None:
    detail = r.json().get("detail")
    return detail.get("reason") if isinstance(detail, dict) else None


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM ue, hr.payroll",
        "SELECT * FROM ue JOIN hr.payroll p ON TRUE",
        "SELECT * FROM ue, `hr.payroll`",
        "SELECT * FROM ue, `hr`.`payroll`",
        "SELECT * FROM ue, `test-data-prj`.`hr`.`payroll`",
        "SELECT * FROM ue, `test-data-prj`.hr.payroll",
        "SELECT * FROM ue WHERE id IN (SELECT id FROM hr.payroll)",
    ],
)
def test_ungranted_physical_path_denied(bq_env, sql):
    r = _post(bq_env, sql)
    assert r.status_code == 403, r.text
    assert _reason(r) == "bq_path_access_denied", r.text
    assert not bq_env["sent"], bq_env["sent"]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM ue, unreg_ds.unreg_tbl",
        "SELECT * FROM ue, `unreg_ds.unreg_tbl`",
        "SELECT * FROM ue, `other-prj`.finance.ue",
    ],
)
def test_unregistered_physical_path_denied(bq_env, sql):
    r = _post(bq_env, sql)
    assert r.status_code == 403, r.text
    assert _reason(r) == "bq_path_not_registered", r.text
    assert not bq_env["sent"], bq_env["sent"]


def test_granted_physical_path_allowed(bq_env):
    _grant(bq_env["secret"], "raw-path-payroll")
    r = _post(bq_env, "SELECT * FROM ue, hr.payroll")
    assert _reason(r) not in {"bq_path_access_denied", "bq_path_not_registered"}, r.text
    assert bq_env["sent"], r.text


def test_registered_name_and_cte_still_allowed(bq_env):
    r = _post(bq_env, "WITH x AS (SELECT * FROM ue) SELECT x.id, ue.id FROM x JOIN ue ON x.id = ue.id")
    assert _reason(r) not in {"bq_path_access_denied", "bq_path_not_registered"}, r.text
    assert bq_env["sent"], r.text


def test_policied_physical_path_denied_even_when_granted(bq_env):
    from src.repositories import table_registry_repo

    table_registry_repo().set_access_policy(bq_env["secret"], "SELECT * FROM payroll WHERE 1=0", None, "admin1")
    _grant(bq_env["secret"], "raw-path-payroll")
    r = _post(bq_env, "SELECT * FROM ue, hr.payroll")
    assert r.status_code == 403, r.text
    assert _reason(r) == "bq_path_policied", r.text


def test_admin_unaffected(bq_env):
    r = _post(bq_env, "SELECT * FROM ue, unreg_ds.unreg_tbl", token_key="admin_token")
    assert _reason(r) not in {"bq_path_access_denied", "bq_path_not_registered"}, r.text
    assert bq_env["sent"], r.text


@pytest.mark.parametrize(
    ("sql", "reason"),
    [
        ("SELECT * FROM ue, `hr.pay*`", "bq_path_not_registered"),
        ("SELECT * FROM ue, hr.tvf(1)", "bq_path_not_registered"),
        ("SELECT * FROM ue, EXTERNAL_QUERY('conn', 'SELECT 1')", "bq_path_not_registered"),
    ],
)
def test_other_unvetted_references_denied(bq_env, sql, reason):
    r = _post(bq_env, sql)
    assert r.status_code == 403, r.text
    assert _reason(r) == reason, r.text
    assert not bq_env["sent"], bq_env["sent"]


def test_cross_source_join_on_duckdb_main_schema_not_gated(bq_env):
    orders = _register("orders", "in.c-sales", "orders", source_type="keboola", query_mode="local")
    _grant(orders, "raw-path-orders")
    r = _post(bq_env, "SELECT * FROM ue JOIN main.orders o ON ue.id = o.id")
    assert _reason(r) not in {"bq_path_access_denied", "bq_path_not_registered", "bq_path_policied"}, r.text


def test_pushed_down_main_dataset_still_gated(bq_env):
    r = _post(bq_env, "SELECT * FROM ue, main.payroll")
    assert r.status_code == 403, r.text
    assert _reason(r) == "bq_path_not_registered", r.text
