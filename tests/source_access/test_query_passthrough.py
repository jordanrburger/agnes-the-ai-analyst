from __future__ import annotations

from types import SimpleNamespace

import pyarrow as pa
import pytest

from connectors.bigquery.delegated import run_user_query_to_arrow as _REAL_USER_RUNNER
from src.source_access.refusals import SourceAccessRefusal
from tests.helpers.analytics_catalog import GateCatalog
from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.passthrough_fixture import (  # noqa: F401
    DEFAULT_CAP,
    UE_ROW,
    _auth,
    _BoomClientBqAccess,
    _no_bigquery_on_analytics,
    _RecordingAnalytics,
    _register,
    _UserRunner,
    passthrough,
)


def test_passthrough_without_credential_refuses(passthrough):
    import connectors.bigquery.delegated as sa_bq

    def _missing(user_id, *, connection_key):
        raise SourceAccessRefusal("credential_missing", user_id=user_id)

    passthrough.monkeypatch.setattr(sa_bq, "get_valid_access_token", _missing)
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "credential_missing"
    assert detail["connection"] == "bigquery"
    assert "connect_url" in detail
    assert "rows" not in r.json()
    assert passthrough.runner.calls == []
    _no_bigquery_on_analytics(passthrough.analytics)


def test_passthrough_executes_with_user_client_not_analytics(passthrough):
    from src.result_rows import result_bytes_budget

    r = passthrough.client.post(
        "/api/query",
        json={"sql": "SELECT count(*) FROM ue WHERE country = 'CZ'", "limit": 2},
        headers=_auth(passthrough.token),
    )

    assert r.status_code == 200, r.text
    body = r.json()
    assert body["columns"] == ["n"]
    assert body["rows"] == [[1], [2]]
    assert (body["truncated"], body["truncated_reason"]) == (False, None)
    assert body["bytes_scanned"] == 2048
    assert body["bytes_scanned_basis"] == "job"
    [call] = passthrough.runner.calls
    assert call["bq"].user_id == "admin1"
    assert passthrough.token_calls == ["admin1"]
    sql = call["sql"]
    assert "`test-data-prj.fin.ue`" in sql
    assert "country = 'CZ'" in sql
    assert "_bqq_outer" in sql and sql.rstrip().endswith("LIMIT 3")
    assert "bigquery_query(" not in sql
    assert call["labels"]
    _no_bigquery_on_analytics(passthrough.analytics)

    with result_bytes_budget(15):
        capped = passthrough.client.post(
            "/api/query",
            json={"sql": "SELECT count(*) FROM ue WHERE country = 'CZ'", "limit": 2},
            headers=_auth(passthrough.token),
        )
    assert capped.status_code == 200, capped.text
    capped_body = capped.json()
    assert capped_body["rows"] == [[1]]
    assert (capped_body["truncated_reason"], capped_body["truncated_limit"]) == ("size_cap", 15)


def test_dry_run_uses_user_credential(passthrough):
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 200, r.text
    [call] = passthrough.runner.calls
    assert call["max_bytes_billed"] == DEFAULT_CAP


def test_a_query_without_a_deadline_gets_the_configured_bigquery_timeout(passthrough):
    passthrough.monkeypatch.setattr("connectors.bigquery.delegated.query_timeout_s", lambda: 42.0)

    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 200, r.text
    [call] = passthrough.runner.calls
    assert call["timeout_s"] == 42.0


def test_a_shorter_caller_deadline_wins_over_the_configured_timeout(passthrough):
    from app.api.query import run_catalog_query

    passthrough.monkeypatch.setattr("connectors.bigquery.delegated.query_timeout_s", lambda: 600.0)

    run_catalog_query("SELECT * FROM ue", user=_admin_user(), max_rows=10, timeout_s=30)

    [call] = passthrough.runner.calls
    assert 0 < call["timeout_s"] <= 30


def test_configured_cap_is_the_bytes_billed_limit(passthrough):
    passthrough.monkeypatch.setattr("app.api.query._default_remote_query_cap_bytes", lambda: 12345)
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 200, r.text
    assert passthrough.runner.calls[0]["max_bytes_billed"] == 12345


def test_real_executor_goes_over_jobs_query(passthrough):
    import connectors.bigquery.delegated as sa_bq

    seen: list[dict] = []

    class _Rows:
        def to_arrow(self, create_bqstorage_client=True):
            return pa.table({"x": [7]})

    class _Job:
        job_id = "job_real"
        total_bytes_processed = 99
        total_bytes_billed = 10_485_760
        location = "EU"

        def result(self, timeout=None):
            return _Rows()

    class _Client:
        def query(self, sql, job_config=None, location=None, api_method=None, timeout=None):
            assert api_method == "QUERY", f"jobs.insert-style call: api_method={api_method!r}"
            seen.append({"sql": sql, "max": job_config.maximum_bytes_billed})
            return _Job()

    passthrough.monkeypatch.setattr(sa_bq, "run_user_query_to_arrow", _REAL_USER_RUNNER)
    passthrough.monkeypatch.setattr(sa_bq.UserBqAccess, "client", lambda self: _Client())

    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [[7]]
    assert len(seen) == 1 and seen[0]["max"] == DEFAULT_CAP


def test_cross_source_join_refused_in_passthrough(passthrough):
    _register("loc_orders", name="orders", source_type="keboola", bucket="bkt", query_mode="local")
    r = passthrough.client.post(
        "/api/query",
        json={"sql": "SELECT * FROM ue JOIN orders ON ue.id = orders.id"},
        headers=_auth(passthrough.token),
    )

    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "cross_source_passthrough_unsupported"
    assert "on their own" in detail["hint"]
    assert passthrough.runner.calls == []
    _no_bigquery_on_analytics(passthrough.analytics)
    assert passthrough.analytics.sqls == [] or all("orders" not in s for s in passthrough.analytics.fetched)


def test_parse_error_does_not_fall_back_in_passthrough(passthrough):
    from google.api_core.exceptions import BadRequest

    passthrough.runner.exc = BadRequest("Syntax error: Unexpected token at [1:42]")
    r = passthrough.client.post("/api/query", json={"sql": "SELECT x::INT FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 400, r.text
    assert "Syntax error" in str(r.json()["detail"])
    assert len(passthrough.runner.calls) == 1
    _no_bigquery_on_analytics(passthrough.analytics)


def test_access_denied_maps_to_protected_in_source(passthrough):
    from google.api_core.exceptions import Forbidden

    passthrough.runner.exc = Forbidden(
        "Access Denied: Table test-data-prj:fin.ue: User does not have permission to query table.",
        errors=[{"reason": "accessDenied", "message": "Access Denied: Table test-data-prj:fin.ue: User does not"}],
    )
    from src.repositories import data_packages_repo, resource_grants_repo, user_groups_repo

    passthrough.monkeypatch.setattr("app.services.restricted_tables.access_requests_enabled", lambda: True)
    package_id = data_packages_repo().create(
        name="Unit economics", slug="unit-economics", description=None, icon=None, color=None, created_by="seed"
    )
    data_packages_repo().add_table(package_id, "bq.fin.ue", added_by="seed")
    admin_group = next(g["id"] for g in user_groups_repo().list_all() if g["name"] == "Admin")
    resource_grants_repo().create(group_id=admin_group, resource_type="data_package", resource_id=package_id)
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "protected_in_source"
    assert detail["restricted_by"] == "source"
    assert detail["tables"] == ["bq.fin.ue"]
    assert [(p["slug"], p["url"].endswith("/catalog/p/unit-economics")) for p in detail["request_access_packages"]] == [
        ("unit-economics", True)
    ]
    _no_bigquery_on_analytics(passthrough.analytics)


def test_bytes_billed_limit_maps_to_remote_scan_too_large(passthrough):
    from google.api_core.exceptions import BadRequest

    passthrough.runner.exc = BadRequest(
        "Query exceeded limit for bytes billed: 5368709120. 10485760000 or higher required.",
        errors=[{"reason": "bytesBilledLimitExceeded", "message": "Query exceeded limit for bytes billed"}],
    )
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "remote_scan_too_large"
    assert detail["limit_bytes"] == DEFAULT_CAP
    assert detail["scan_bytes"] is None
    assert "snapshot" not in detail["suggestion"]


def test_withheld_bytes_are_unknown_not_zero(passthrough):
    recorded: list[tuple] = []

    class _Tracker:
        def check_daily_budget(self, *a, **k):
            return None

        def acquire(self, *a, **k):
            import contextlib

            return contextlib.nullcontext()

        def record_bytes(self, *a, **k):
            recorded.append((a, k))

    passthrough.monkeypatch.setattr("app.api.query._build_quota_tracker", lambda: _Tracker())
    passthrough.runner.job_info = {"bq_job_id": "job_rls", "bytes_scanned": None, "bytes_billed": None}
    audits: list[dict] = []

    class _Audit:
        def log(self, **kw):
            audits.append(kw)

    passthrough.monkeypatch.setattr("app.api.query.audit_repo", lambda: _Audit())
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 200, r.text
    assert r.json()["bytes_scanned"] is None
    assert recorded == []
    [row] = [a for a in audits if a.get("action") == "query.remote"]
    assert row["params"]["credential"] == "delegated"
    assert row["params"]["bq_job_id"] == "job_rls"
    assert row["params"]["bytes_scanned"] is None
    assert row["params"]["bytes_billed"] is None


def test_known_bytes_are_charged_and_audited(passthrough):
    recorded: list[int] = []

    class _Tracker:
        def check_daily_budget(self, *a, **k):
            return None

        def acquire(self, *a, **k):
            import contextlib

            return contextlib.nullcontext()

        def record_bytes(self, user, n):
            recorded.append(n)

    passthrough.monkeypatch.setattr("app.api.query._build_quota_tracker", lambda: _Tracker())
    audits: list[dict] = []

    class _Audit:
        def log(self, **kw):
            audits.append(kw)

    passthrough.monkeypatch.setattr("app.api.query.audit_repo", lambda: _Audit())
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 200, r.text
    assert recorded == [2048]
    [row] = [a for a in audits if a.get("action") == "query.remote"]
    assert row["params"]["credential"] == "delegated"
    assert row["params"]["bq_job_id"] == "job_user_1"
    assert row["params"]["bytes_billed"] == 10_485_760


def test_service_mode_unchanged(seeded_app, monkeypatch):
    import connectors.bigquery.delegated as sa_bq

    set_bigquery_connection_mode("service")

    def _trap(*a, **k):
        raise AssertionError("user credential path used in service mode")

    monkeypatch.setattr(sa_bq, "user_bq_access", _trap)
    monkeypatch.setattr(sa_bq, "run_user_query_to_arrow", _trap)
    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", lambda *a, **k: 1024, raising=False)

    from tests.source_access.test_service_bq_references import _service_bq

    service = _service_bq()
    monkeypatch.setattr("app.api.query.get_bq_access", lambda: service, raising=False)
    analytics = _RecordingAnalytics()
    monkeypatch.setattr(
        "app.api.query.get_analytics_db_readonly", lambda *a, **k: GateCatalog(analytics), raising=False
    )
    _register("bq.fin.ue", name="ue", source_table="ue")

    r = seeded_app["client"].post(
        "/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(seeded_app["admin_token"])
    )

    assert r.status_code == 200, r.text
    assert len(service.client().calls) == 1
    assert not any("bigquery_query(" in s for s in analytics.fetched)


def test_local_only_query_needs_no_credential_in_passthrough(passthrough):
    import connectors.bigquery.delegated as sa_bq

    def _trap(*a, **k):
        raise AssertionError("credential looked up for a local-only statement")

    passthrough.monkeypatch.setattr(sa_bq, "user_bq_access", _trap)
    r = passthrough.client.post("/api/query", json={"sql": "SELECT 1 AS x"}, headers=_auth(passthrough.token))
    assert r.status_code == 200, r.text


REMOTE_POLICY_SQL = "SELECT * FROM invoices WHERE list_contains($user_groups, unit)"


def test_policied_remote_uses_user_bq(passthrough):
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.users import UserRepository
    from tests.conftest import grant_table_via_package

    passthrough.monkeypatch.setenv("AGNES_ACCESS_POLICIES_ENABLED", "true")
    conn = get_system_db()
    try:
        registry = TableRegistryRepository(conn)
        registry.register(
            id="bq.fin.invoices",
            name="invoices",
            source_type="bigquery",
            bucket="fin",
            source_table="invoices",
            query_mode="remote",
        )
        registry.set_access_policy("bq.fin.invoices", sql=REMOTE_POLICY_SQL, note="unit", updated_by="admin")
        UserRepository(conn).create(id="u_team_a", email="team-a@example.com", name="Team A")
        grant_table_via_package(conn, "bq.fin.invoices", "u_team_a", group_name="TeamA")
    finally:
        conn.close()

    r = passthrough.client.post(
        "/api/query",
        json={"sql": "SELECT * FROM invoices"},
        headers=_auth(create_access_token("u_team_a", "team-a@example.com")),
    )

    assert r.status_code == 200, r.text
    [call] = passthrough.runner.calls
    assert call["bq"].user_id == "u_team_a"
    assert "@user_groups" in call["sql"]
    assert call["query_parameters"], "the policy's identity values must be bound as parameters"
    assert call["max_bytes_billed"] == DEFAULT_CAP
    assert r.json()["row_scope"] is not None
    _no_bigquery_on_analytics(passthrough.analytics)


def _fake_session(origin=None, *, surface="api", agent_id="agent_1"):
    return SimpleNamespace(origin=origin, surface=SimpleNamespace(value=surface), agent_id=agent_id)


@pytest.fixture
def sessions(monkeypatch):
    import src.source_access.session_origin as so

    table: dict[str, object] = {}
    monkeypatch.setattr(so, "_get_session", lambda sid: table.get(sid))
    return table


def _chat_token(chat_session_id, scope="chat"):
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from tests.conftest import grant_table_via_package

    conn = get_system_db()
    try:
        grant_table_via_package(conn, "bq.fin.ue", "analyst1", group_name="UeReaders")
    finally:
        conn.close()
    if scope == "mcp-oauth":
        from tests.helpers.auth import mint_mcp_oauth_token

        return mint_mcp_oauth_token("analyst1", "analyst@test.com", chat_session_id=chat_session_id)
    return create_access_token(
        "analyst1", "analyst@test.com", extra_claims={"scope": scope, "chat_session_id": chat_session_id}
    )


@pytest.mark.parametrize(
    "user",
    [
        {"id": "admin1", "email": "admin@test.com", "token_type": "agent_pat"},
        {"id": "admin1", "email": "admin@test.com", "pat_kind": "agent_pat"},
        {"id": "admin1", "email": "admin@test.com", "pat_scope": "data-app:sales"},
    ],
    ids=["agent_pat_token_type", "agent_pat_kind", "data_app_owner_mode"],
)
def test_service_pat_principal_refused(passthrough, user):
    from app.api.query import _passthrough_bq_or_none

    with pytest.raises(SourceAccessRefusal) as exc:
        _passthrough_bq_or_none(user, None, rows=[UE_ROW])
    assert exc.value.reason == "principal_unresolvable"
    assert passthrough.token_calls == []


def _agent_principal(*, caller_id, caller_email, session_id="sess_1"):
    from app.auth.session_principal import AgentPrincipal

    return AgentPrincipal(
        session_id=session_id,
        agent_id="agent_1",
        owner_user_id="admin1",
        owner_email="admin@test.com",
        intersection={},
        caller_user_id=caller_id,
        caller_email=caller_email,
    )


def test_agent_principal_uses_running_person_credential(passthrough, sessions):
    from app.api.query import _passthrough_bq_or_none

    sessions["sess_shared"] = _fake_session("session")
    sessions["sess_sched"] = _fake_session("schedule")

    shared = _passthrough_bq_or_none(
        _agent_principal(caller_id="analyst1", caller_email="analyst@test.com", session_id="sess_shared"),
        None,
        rows=[UE_ROW],
    )
    owner_scheduled = _passthrough_bq_or_none(
        _agent_principal(caller_id="admin1", caller_email="admin@test.com", session_id="sess_sched"),
        None,
        rows=[UE_ROW],
    )

    assert shared.bq.user_id == "analyst1"
    assert owner_scheduled.bq.user_id == "admin1"
    assert passthrough.token_calls == ["analyst1", "admin1"]


@pytest.mark.parametrize("origin", ["agent_pat", "service", None])
def test_agent_pat_started_session_refused_agent_principal(passthrough, sessions, origin):
    from app.api.query import _passthrough_bq_or_none

    sessions["sess_pat"] = _fake_session(origin)
    with pytest.raises(SourceAccessRefusal) as exc:
        _passthrough_bq_or_none(
            _agent_principal(caller_id="admin1", caller_email="admin@test.com", session_id="sess_pat"),
            None,
            rows=[UE_ROW],
        )
    assert exc.value.reason == "principal_unresolvable"
    assert exc.value.user_id == "admin1"
    assert passthrough.token_calls == []


def test_agent_pat_session_with_plain_owner_token_refused_via_real_auth(passthrough, sessions):
    sessions["sess_pat"] = _fake_session("agent_pat")
    token = _chat_token("sess_pat")
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(token))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "principal_unresolvable"
    assert passthrough.token_calls == []
    assert passthrough.runner.calls == []


def test_kai_mcp_oauth_token_session_is_checked(passthrough, sessions):
    sessions["sess_kai"] = _fake_session("agent_pat")
    token = _chat_token("sess_kai", scope="mcp-oauth")
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(token))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "principal_unresolvable"


def test_interactive_owner_session_allowed_via_real_auth(passthrough, sessions):
    sessions["sess_web"] = _fake_session("session", surface="web", agent_id=None)
    token = _chat_token("sess_web")
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(token))

    assert r.status_code == 200, r.text
    assert passthrough.token_calls == ["analyst1"]
    assert passthrough.runner.calls[0]["bq"].user_id == "analyst1"
    assert passthrough.claims == [("sess_web", "analyst1")]


def test_delegated_child_of_agent_pat_session_refused(passthrough, sessions):
    from app.api.query import _passthrough_bq_or_none
    from src.source_access.session_origin import origin_for_request

    sessions["sess_parent"] = _fake_session("agent_pat")
    child_origin = origin_for_request(
        None, _agent_principal(caller_id="admin1", caller_email="admin@test.com", session_id="sess_parent")
    )
    sessions["sess_child"] = _fake_session(child_origin)

    with pytest.raises(SourceAccessRefusal) as exc:
        _passthrough_bq_or_none(
            _agent_principal(caller_id="admin1", caller_email="admin@test.com", session_id="sess_child"),
            None,
            rows=[UE_ROW],
        )
    assert exc.value.reason == "principal_unresolvable"


class _Quota:
    def __init__(self):
        self.recorded: list[int] = []

    def check_daily_budget(self, *a, **k):
        return None

    def acquire(self, *a, **k):
        import contextlib

        return contextlib.nullcontext()

    def record_bytes(self, *, user, n):
        self.recorded.append(n)


def _admin_user():
    from src.repositories import users_repo

    return users_repo().get_by_id("admin1")


@pytest.mark.parametrize(
    "sql",
    ["SELECT * FROM ue WHERE x = 1", "SELECT * FROM ue JOIN orders USING (id)"],
    ids=["bigquery_only", "cross_source"],
)
def test_remote_select_is_refused_local_copy_forbidden(passthrough, sql):
    from app.api.query import run_remote_select_to_arrow

    _register("loc_orders", name="orders", source_type="keboola", bucket="bkt", query_mode="local")
    quota = _Quota()
    with pytest.raises(SourceAccessRefusal) as exc:
        run_remote_select_to_arrow(None, _admin_user(), sql, _BoomClientBqAccess(), quota)
    assert exc.value.reason == "local_copy_forbidden"
    assert passthrough.token_calls == []
    assert passthrough.runner.calls == []
    assert quota.recorded == []
    _no_bigquery_on_analytics(passthrough.analytics)


@pytest.mark.parametrize(
    ("exc", "status", "reason"),
    [
        ("error", 500, "policy_error"),
        ("identity", 403, "policy_identity_unresolvable"),
        ("collision", 400, "policy_name_collision"),
    ],
)
def test_policy_failures_on_the_passthrough_arm_map_like_the_service_arm(passthrough, exc, status, reason):
    from src.access_policy import PolicyError, PolicyIdentityUnresolvable, PolicyNameCollision

    raised = {
        "error": PolicyError("bq.fin.ue"),
        "identity": PolicyIdentityUnresolvable("no groups"),
        "collision": PolicyNameCollision("bq.fin.ue"),
    }[exc]

    def _raise(*a, **k):
        raise raised

    passthrough.monkeypatch.setattr("app.api.query._run_passthrough_select", _raise)
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == status, r.text
    assert r.json()["detail"]["reason"] == reason


class _AuditRecorder:
    def __init__(self):
        self.rows: list[dict] = []

    def log(self, **kw):
        self.rows.append(kw)


def test_http_error_audit_carries_the_delegated_credential(passthrough):
    from google.api_core.exceptions import BadRequest

    audit = _AuditRecorder()
    passthrough.monkeypatch.setattr("app.api.query.audit_repo", lambda: audit)
    passthrough.monkeypatch.setattr("app.api.query.log_safe", lambda **kw: audit.log(**kw))
    passthrough.runner.exc = BadRequest(
        "Query exceeded limit for bytes billed",
        errors=[{"reason": "bytesBilledLimitExceeded", "message": "Query exceeded limit for bytes billed"}],
    )
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 400, r.text
    [row] = audit.rows
    assert row["action"] == "query.remote"
    assert row["params"]["credential"] == "delegated"


def test_bigquery_failure_audit_is_remote_and_delegated(passthrough):
    from google.api_core.exceptions import BadRequest

    audit = _AuditRecorder()
    passthrough.monkeypatch.setattr("app.api.query.audit_repo", lambda: audit)
    passthrough.monkeypatch.setattr("app.api.query.log_safe", lambda **kw: audit.log(**kw))
    passthrough.runner.exc = BadRequest("Syntax error: Unexpected token at [1:42]")
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 400, r.text
    [row] = audit.rows
    assert row["action"] == "query.remote"
    assert row["params"]["credential"] == "delegated"


def test_daily_budget_is_checked_before_the_credential(passthrough):
    from app.api.v2_quota import QuotaExceededError

    class _Exhausted:
        def check_daily_budget(self, *a, **k):
            raise QuotaExceededError("daily_bytes", 10, 5, 60)

    passthrough.monkeypatch.setattr("app.api.query._build_quota_tracker", lambda: _Exhausted())
    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 429, r.text
    assert r.json()["detail"]["reason"] == "daily_byte_cap_exceeded"
    assert passthrough.token_calls == []


def test_shared_live_data_is_refused_in_passthrough(passthrough):
    from app.api.query import run_catalog_query

    with pytest.raises(SourceAccessRefusal) as exc:
        run_catalog_query("SELECT * FROM ue", user=_admin_user(), shared_identity=True)
    assert exc.value.reason == "passthrough_path_unsupported"
    assert "per-viewer" in exc.value.hint
    assert passthrough.token_calls == []
    assert passthrough.runner.calls == []


def test_viewer_live_data_reads_with_the_viewers_credential(passthrough):
    from src.artifacts.query_runner import CatalogRunner

    result = CatalogRunner().run("SELECT * FROM ue", user=_admin_user(), max_rows=10, timeout_s=30)

    assert result.rows == [[1], [2]]
    assert passthrough.token_calls == ["admin1"]


def test_catalog_runner_refuses_shared_identity_in_passthrough(passthrough):
    from src.artifacts.query_runner import CatalogRunner

    with pytest.raises(SourceAccessRefusal) as exc:
        CatalogRunner().run("SELECT * FROM ue", user=_admin_user(), max_rows=10, timeout_s=30, shared_identity=True)
    assert exc.value.reason == "passthrough_path_unsupported"
    assert passthrough.token_calls == []


def _session_request(session_id):
    return SimpleNamespace(state=SimpleNamespace(token_payload={"scope": "chat", "chat_session_id": session_id}))


def test_viewer_live_data_inside_an_agent_pat_session_refused(passthrough, sessions):
    from src.artifacts.query_runner import CatalogRunner

    sessions["sess_pat"] = _fake_session("agent_pat")
    with pytest.raises(SourceAccessRefusal) as exc:
        CatalogRunner().run(
            "SELECT * FROM ue", user=_admin_user(), max_rows=10, timeout_s=30, http_request=_session_request("sess_pat")
        )
    assert exc.value.reason == "principal_unresolvable"
    assert passthrough.token_calls == []
    assert passthrough.runner.calls == []


def test_viewer_live_data_inside_a_person_session_reads_as_the_person(passthrough, sessions):
    from src.artifacts.query_runner import CatalogRunner

    sessions["sess_web"] = _fake_session("session", surface="web", agent_id=None)
    result = CatalogRunner().run(
        "SELECT * FROM ue", user=_admin_user(), max_rows=10, timeout_s=30, http_request=_session_request("sess_web")
    )
    assert result.rows == [[1], [2]]
    assert passthrough.token_calls == ["admin1"]
