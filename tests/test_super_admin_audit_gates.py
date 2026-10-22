from __future__ import annotations

import re

import pytest

from app.resource_types import ResourceType

AUDIT_ROUTES: list[tuple[str, str]] = [
    ("GET", "/api/admin/activity"),
    ("GET", "/api/admin/activity/health"),
    ("GET", "/api/admin/activity/sync"),
    ("GET", "/api/admin/observability/facets"),
    ("GET", "/api/admin/observability/kpis"),
    ("GET", "/api/admin/observability/views"),
    ("POST", "/api/admin/observability/views"),
    ("DELETE", "/api/admin/observability/views/{view_id}"),
    ("GET", "/api/admin/users/{user_id}/activity"),
    ("GET", "/api/admin/session-analysis/audit"),
]

_AUDIT_LOG_ACCESS_REQUIRED = "audit_log_access_required"
_ADMIN_REQUIRED = "Admin access required"

ROOT = {"id": "root1", "email": "root@test.com"}
OTHERS = ("colleague1", "colleague2")


def _concrete(path_template: str) -> str:
    return re.sub(r"\{(\w+)\}", "x", path_template)


def _call(client, method: str, path_template: str, headers: dict):
    kwargs = {"json": {}} if method in {"PUT", "POST"} else {}
    return client.request(method, _concrete(path_template), headers=headers, **kwargs)


def _bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _new_group(name: str) -> dict:
    from src.repositories import user_groups_repo

    return user_groups_repo().create(name=name, description="test", created_by="test")


def _join(user_id: str, group: dict) -> None:
    from src.repositories import user_group_members_repo

    user_group_members_repo().add_member(user_id=user_id, group_id=group["id"], source="admin", added_by="test")


def _grant(group: dict, right: ResourceType) -> None:
    from src.repositories import resource_grants_repo

    resource_grants_repo().create(
        group_id=group["id"], resource_type=right.value, resource_id=right.value, assigned_by="test"
    )


def _give_right(user_id: str, right: ResourceType = ResourceType.AUDIT_LOG_ACCESS) -> None:
    group = _new_group(f"Auditors {user_id}")
    _join(user_id, group)
    _grant(group, right)


@pytest.mark.parametrize(("method", "path"), AUDIT_ROUTES, ids=[f"{m} {p}" for m, p in AUDIT_ROUTES])
def test_audit_routes_refuse_admin_without_the_right(seeded_app, super_admin_on, method, path):
    client, headers = seeded_app["client"], _bearer(seeded_app["admin_token"])

    before = _call(client, method, path, headers)
    assert before.status_code != 403, before.text

    super_admin_on(["root@test.com"])
    refused = _call(client, method, path, headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"] == _AUDIT_LOG_ACCESS_REQUIRED


def test_admin_holding_the_right_passes_every_audit_route(seeded_app, super_admin_on):
    super_admin_on(["root@test.com"])
    _give_right("admin1")
    client, headers = seeded_app["client"], _bearer(seeded_app["admin_token"])
    for method, path in AUDIT_ROUTES:
        response = _call(client, method, path, headers)
        assert response.status_code != 403, f"{method} {path}: {response.text}"


def test_non_admin_holder_reads_but_cannot_act(seeded_app, super_admin_on):
    super_admin_on(["root@test.com"])
    _give_right("analyst1")
    client, headers = seeded_app["client"], _bearer(seeded_app["analyst_token"])

    assert client.get("/api/admin/activity", headers=headers).status_code == 200
    assert client.get("/api/admin/observability/facets", headers=headers).status_code == 200

    refused = client.post("/api/admin/observability/views", json={}, headers=headers)
    assert refused.status_code == 403
    assert refused.json()["detail"] == _ADMIN_REQUIRED


def test_non_admin_without_the_right_is_refused_on_reads(seeded_app, super_admin_on):
    super_admin_on(["root@test.com"])
    response = seeded_app["client"].get("/api/admin/activity", headers=_bearer(seeded_app["analyst_token"]))
    assert response.status_code == 403
    assert response.json()["detail"] == _AUDIT_LOG_ACCESS_REQUIRED


def test_listed_super_admin_reads_the_audit_log_without_a_grant(seeded_app, super_admin_on):
    from app.auth.jwt import create_access_token
    from src.repositories import users_repo

    users_repo().create(id=ROOT["id"], email=ROOT["email"], name="Root")
    super_admin_on([ROOT["email"]])
    token = create_access_token(ROOT["id"], ROOT["email"])
    response = seeded_app["client"].get("/api/admin/activity", headers=_bearer(token))
    assert response.status_code == 200


def test_activity_page_declares_audit_log_access():
    from app.web import spa

    required = {route.path: route.requires for route in spa.SPA_ROUTES if route.requires == "audit_log_access"}
    assert required == {"/admin/activity": "audit_log_access"}


def test_activity_page_needs_the_right(seeded_app, super_admin_on):
    client = seeded_app["client"]
    admin, analyst = _bearer(seeded_app["admin_token"]), _bearer(seeded_app["analyst_token"])

    assert client.get("/admin/activity", headers=admin).status_code == 200

    super_admin_on(["root@test.com"])
    refused = client.get("/admin/activity", headers=admin)
    assert refused.status_code == 403
    assert refused.json()["detail"] == _AUDIT_LOG_ACCESS_REQUIRED

    _give_right("analyst1")
    assert client.get("/admin/activity", headers=analyst).status_code == 200


@pytest.fixture
def audited(seeded_app):
    from connectors.internal.registry import ensure_internal_package_seeded, ensure_internal_tables_registered
    from src.db import get_system_db
    from src.repositories import audit_repo

    ensure_internal_package_seeded(newly_registered=ensure_internal_tables_registered())
    for user_id in ("admin1", *OTHERS):
        audit_repo().log(user_id=user_id, action="probe.seed", resource="r")
    conn = get_system_db()
    try:
        for session_file, session_id, username, user_id in (
            ("admin/s1.jsonl", "s-ad-1", "admin", "admin1"),
            ("one/s1.jsonl", "s-c1-1", "one", OTHERS[0]),
            ("two/s1.jsonl", "s-c2-1", "two", OTHERS[1]),
        ):
            conn.execute(
                "INSERT INTO usage_session_summary "
                "(session_file, session_id, username, user_id, tool_calls, tool_errors, processor_version) "
                "VALUES (?, ?, ?, ?, 1, 0, 1)",
                [session_file, session_id, username, user_id],
            )
    finally:
        conn.close()
    return seeded_app


def _query(app: dict, sql: str, *, dry_run: bool = False):
    body = {"sql": sql, "dry_run": True} if dry_run else {"sql": sql}
    return app["client"].post("/api/query", json=body, headers=_bearer(app["admin_token"]))


def _audit_users(app: dict) -> set[str]:
    response = _query(app, "SELECT DISTINCT user_id FROM agnes_audit")
    assert response.status_code == 200, response.text
    return {row[0] for row in response.json()["rows"]}


def test_agnes_audit_rows_are_own_only_without_the_right(audited, super_admin_on):
    assert _audit_users(audited) >= {"admin1", *OTHERS}

    super_admin_on(["root@test.com"])
    assert _audit_users(audited) == {"admin1"}

    sessions = _query(audited, "SELECT COUNT(*) FROM agnes_sessions")
    assert sessions.status_code == 200, sessions.text
    assert sessions.json()["rows"][0][0] == 3


def test_agnes_audit_scope_is_decided_per_table_in_one_statement(audited, super_admin_on):
    super_admin_on(["root@test.com"])
    response = _query(
        audited,
        "SELECT (SELECT COUNT(DISTINCT user_id) FROM agnes_audit), (SELECT COUNT(*) FROM agnes_sessions)",
    )
    assert response.status_code == 200, response.text
    assert response.json()["rows"] == [[1, 3]]
    assert response.json()["row_scope"]["policied_tables"] == ["agnes_audit"]


def test_agnes_audit_dry_run_reports_the_scope_a_real_run_applies(audited, super_admin_on):
    sql = "SELECT COUNT(*) FROM agnes_audit"
    assert _query(audited, sql, dry_run=True).json()["row_scope"] is None

    super_admin_on(["root@test.com"])
    real = _query(audited, sql)
    dry = _query(audited, sql, dry_run=True)
    assert dry.status_code == 200, dry.text
    assert dry.json()["row_scope"] == real.json()["row_scope"] is not None


def test_a_scoped_table_makes_the_whole_statement_run_as_a_restricted_one(audited):
    from connectors.internal.access import InternalAccessError, execute_internal_query
    from src.db import _get_state_dir

    kwargs = {
        "system_db_path": str(_get_state_dir() / "system.duckdb"),
        "user": {"id": "admin1", "email": "admin@test.com"},
        "is_admin": True,
        "scoped_tables": frozenset({"agnes_audit"}),
    }
    _, rows, _ = execute_internal_query(sql="SELECT DISTINCT user_id FROM agnes_audit", **kwargs)
    assert {row[0] for row in rows} == {"admin1"}

    with pytest.raises(InternalAccessError, match="audit_log"):
        execute_internal_query(sql="SELECT DISTINCT audit_log.user_id FROM audit_log, agnes_audit", **kwargs)


def test_holder_reads_everyones_audit_rows(audited, super_admin_on):
    super_admin_on(["root@test.com"])
    assert _audit_users(audited) == {"admin1"}

    _give_right("admin1")
    assert _audit_users(audited) >= {"admin1", *OTHERS}


def test_sample_of_agnes_audit_is_own_only_without_the_right(audited, super_admin_on):
    headers = _bearer(audited["admin_token"])

    def sampled_users() -> set[str]:
        response = audited["client"].get("/api/v2/sample/agnes_audit?n=100", headers=headers)
        assert response.status_code == 200, response.text
        return {row["user_id"] for row in response.json()["rows"]}

    assert sampled_users() >= {"admin1", *OTHERS}

    super_admin_on(["root@test.com"])
    assert sampled_users() == {"admin1"}

    _give_right("admin1")
    assert sampled_users() >= {"admin1", *OTHERS}


def test_sample_of_other_internal_tables_stays_unscoped(audited, super_admin_on):
    super_admin_on(["root@test.com"])
    response = audited["client"].get("/api/v2/sample/agnes_sessions?n=100", headers=_bearer(audited["admin_token"]))
    assert response.status_code == 200, response.text
    assert len(response.json()["rows"]) == 3


def test_cli_error_names_the_missing_right_on_a_403(capsys):
    import typer

    from cli.commands.admin_activity import _handle_error

    class _Response:
        status_code = 403
        text = '{"detail": "audit_log_access_required"}'

        def json(self):
            return {"detail": "audit_log_access_required"}

    with pytest.raises(typer.Exit):
        _handle_error(_Response(), "activity timeline")
    err = capsys.readouterr().err
    assert "audit_log_access_required" in err
    assert "authentication required" not in err


def test_cli_error_keeps_the_login_hint_on_a_401(capsys):
    import typer

    from cli.commands.admin_activity import _handle_error

    class _Response:
        status_code = 401
        text = '{"detail": "Not authenticated"}'

        def json(self):
            return {"detail": "Not authenticated"}

    with pytest.raises(typer.Exit):
        _handle_error(_Response(), "activity timeline")
    assert "authentication required" in capsys.readouterr().err
