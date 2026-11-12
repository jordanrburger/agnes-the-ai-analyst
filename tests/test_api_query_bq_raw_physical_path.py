from __future__ import annotations

import contextlib
from types import SimpleNamespace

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
        "SELECT * FROM `test-data-prj`.hr.payroll",
        "SELECT * FROM `test-data-prj`.`hr`.payroll",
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


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM ue, hr.salaries",
        "SELECT * FROM ue, `hr.salaries`",
        "SELECT * FROM ue, `test-data-prj`.hr.salaries",
        'SELECT * FROM ue, bq."hr"."salaries"',
        "SELECT * FROM ue, `test-data-prj.hr.salaries`",
    ],
)
def test_access_denied_never_names_the_ungranted_table(bq_env, sql):
    _register("salaries_secret", "hr", "salaries")

    r = _post(bq_env, sql)

    assert r.status_code == 403, r.text
    assert _reason(r) == "bq_path_access_denied", r.text
    assert "salaries_secret" not in r.text


def _register_pinned(row_id: str, name: str, bq_fqn: str, bucket: str, source_table: str) -> str:
    from src.repositories import table_registry_repo

    table_registry_repo().register(
        id=row_id,
        name=name,
        source_type="bigquery",
        bucket=bucket,
        source_table=source_table,
        query_mode="remote",
        bq_fqn=bq_fqn,
    )
    return row_id


def _set_policy(row_id: str, name: str) -> None:
    from src.repositories import table_registry_repo

    table_registry_repo().set_access_policy(row_id, f"SELECT * FROM {name} WHERE 1=0", None, "admin1")


@pytest.mark.parametrize(
    "sql",
    [
        'SELECT * FROM bq."finance"."ue"',
        "SELECT * FROM `test-data-prj.finance.ue`",
        "SELECT * FROM `test-data-prj`.finance.ue",
        "SELECT * FROM ue, finance.ue",
    ],
)
def test_ungranted_policied_row_in_another_project_neither_named_nor_blocking(bq_env, sql):
    secret = _register_pinned("bq.secret.ue", "hr_secret_ue", "other-prj.finance.ue", "finance", "ue")
    _set_policy(secret, "hr_secret_ue")

    r = _post(bq_env, sql)

    assert "hr_secret_ue" not in r.text
    assert "bq.secret.ue" not in r.text
    assert _reason(r) not in {"bq_path_policied", "bq_path_access_denied", "bq_path_not_registered"}, r.text
    assert bq_env["sent"], r.text


@pytest.mark.parametrize(
    "sql",
    [
        'SELECT * FROM bq."finance"."ue"',
        "SELECT * FROM `test-data-prj.finance.ue`",
        "SELECT * FROM ue, finance.ue",
    ],
)
def test_ungranted_policied_twin_on_the_same_target_refuses_the_direct_path_without_naming_it(bq_env, sql):
    twin = _register_pinned("bq.twin.ue", "hr_twin_ue", "test-data-prj.finance.ue", "finance_twin", "ue")
    _set_policy(twin, "hr_twin_ue")

    r = _post(bq_env, sql)

    assert r.status_code == 403, r.text
    assert _reason(r) == "bq_path_policied", r.text
    assert r.json()["detail"]["registered_as"] == "ue"
    assert "hr_twin_ue" not in r.text
    assert "bq.twin.ue" not in r.text
    assert not bq_env["sent"], bq_env["sent"]


def test_ungranted_policied_twin_leaves_the_granted_registered_name_readable(bq_env):
    twin = _register_pinned("bq.twin.ue", "hr_twin_ue", "test-data-prj.finance.ue", "finance_twin", "ue")
    _set_policy(twin, "hr_twin_ue")

    r = _post(bq_env, "SELECT * FROM ue")

    assert _reason(r) not in {"bq_path_policied", "bq_path_access_denied", "bq_path_not_registered"}, r.text
    assert "hr_twin_ue" not in r.text


@pytest.mark.parametrize(
    "sql",
    [
        'SELECT * FROM bq."hr"."payroll"',
        "SELECT * FROM `test-data-prj.hr.payroll`",
        "SELECT * FROM ue, hr.payroll",
    ],
)
def test_policied_refusal_names_only_a_granted_row(bq_env, sql):
    granted = _register_pinned("bq.hr.payroll_mine", "payroll_mine", "test-data-prj.hr.payroll", "hr_mine", "payroll")
    _set_policy(granted, "payroll_mine")
    _grant(granted, "raw-path-payroll-mine")
    _set_policy(bq_env["secret"], "payroll")

    r = _post(bq_env, sql)

    assert r.status_code == 403, r.text
    assert _reason(r) == "bq_path_policied", r.text
    assert r.json()["detail"]["registered_as"] == "payroll_mine"
    assert "'payroll'" not in r.text
    assert bq_env["secret"] not in r.text
    assert not bq_env["sent"], bq_env["sent"]


def test_shared_guardrail_never_names_an_ungranted_policied_row(bq_env):
    from app.api.query import _bq_guardrail_inputs

    secret = _register_pinned("bq.secret.ue", "hr_secret_ue", "other-prj.finance.ue", "finance", "ue")
    _set_policy(secret, "hr_secret_ue")
    user = {"id": "analyst1", "email": "analyst1@example.com"}
    for sql in (
        'SELECT * FROM bq."finance"."ue"',
        "SELECT * FROM `test-data-prj.finance.ue`",
        "SELECT * FROM ue, finance.ue",
    ):
        _, _, blocked = _bq_guardrail_inputs(sql, sql.lower(), None, user, [bq_env["ue"]])
        assert blocked is None, (sql, blocked)


class _FakeQuota:
    def check_daily_budget(self, user=None):
        pass

    @contextlib.contextmanager
    def acquire(self, user=None):
        yield

    def record_bytes(self, user=None, n=0):
        pass


_UNGRANTED_POLICIED_FORMS = [
    "SELECT * FROM hr.payroll",
    "SELECT * FROM `test-data-prj.hr.payroll`",
    "SELECT * FROM `test-data-prj`.hr.payroll",
]


@pytest.mark.parametrize("sql", _UNGRANTED_POLICIED_FORMS)
def test_policy_error_on_an_ungranted_table_answers_like_any_ungranted_table(bq_env, sql):
    _set_policy(bq_env["secret"], "payroll")

    r = _post(bq_env, sql)

    assert r.status_code == 403, r.text
    assert _reason(r) == "bq_path_access_denied", r.text
    assert bq_env["secret"] not in r.text
    assert not bq_env["sent"], bq_env["sent"]


@pytest.mark.parametrize("sql", _UNGRANTED_POLICIED_FORMS)
def test_snapshot_policy_error_on_an_ungranted_table_names_nothing(bq_env, sql):
    from fastapi import HTTPException

    from app.api.query import run_remote_select_to_arrow
    from src.db import get_system_db

    _set_policy(bq_env["secret"], "payroll")
    bq = SimpleNamespace(projects=SimpleNamespace(data="test-data-prj", billing="test-data-prj"))
    conn = get_system_db()
    try:
        with pytest.raises(HTTPException) as exc:
            run_remote_select_to_arrow(conn, {"id": "analyst1", "email": "analyst@test.com"}, sql, bq, _FakeQuota())
    finally:
        conn.close()

    assert exc.value.status_code == 403, exc.value.detail
    assert exc.value.detail["reason"] == "bq_path_access_denied", exc.value.detail
    assert bq_env["secret"] not in str(exc.value.detail)


def test_policy_error_on_a_granted_table_still_names_it(bq_env, monkeypatch):
    import app.api.query as q
    from src.access_policy import PolicyError

    _grant(bq_env["secret"], "raw-path-payroll")

    def _failing_rewrite(*_a, **_k):
        raise PolicyError(bq_env["secret"])

    monkeypatch.setattr(q, "rewrite_sql", _failing_rewrite)
    r = _post(bq_env, "SELECT * FROM payroll")

    assert r.status_code == 500, r.text
    assert r.json()["detail"] == {"reason": "policy_error", "table": bq_env["secret"]}


@pytest.mark.parametrize("data_project_twin", [False, True])
def test_a_grant_in_another_project_does_not_open_the_same_path_in_the_data_project(bq_env, data_project_twin):
    pinned = _register_pinned("bq.fin.t_other", "p_t", "other-prj.fin.t", "fin", "t")
    _grant(pinned, "raw-path-p-t")
    if data_project_twin:
        _register_pinned("bq.fin.t_data", "d_t", "test-data-prj.fin.t", "fin", "t")

    r = _post(bq_env, 'SELECT * FROM bq."fin"."t"')

    assert r.status_code == 403, r.text
    assert _reason(r) == "bq_path_access_denied", r.text
    assert "d_t" not in r.text
    assert not bq_env["sent"], bq_env["sent"]
