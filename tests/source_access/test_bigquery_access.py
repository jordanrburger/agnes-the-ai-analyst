from __future__ import annotations

import pytest
from google.api_core import exceptions as gexc

from connectors.bigquery import delegated as sa_bq
from connectors.bigquery.access import BqAccess, BqAccessError, BqProjects
from src.source_access.principal import PassthroughHuman
from src.source_access.refusals import SourceAccessRefusal

POLICY_TAG_MESSAGE = (
    "Access Denied: BigQuery BigQuery: User has neither fine-grained reader nor masked get "
    'permission to get data protected by policy tag "agnes_acl_test : PII" on column '
    "example-project.src_hr.employees.ssn."
)
POLICY_TAG_ERRORS = [
    {
        "reason": "accessDenied",
        "location": "projects/123/locations/us-central1/taxonomies/456/policyTags/789",
        "message": POLICY_TAG_MESSAGE,
    }
]
TABLE_DENIED_MESSAGE = (
    "Access Denied: Table example-project:dv_restricted.v_audit_log: User does not have "
    "permission to query table example-project:dv_restricted.v_audit_log, or perhaps it does not exist."
)
TABLE_DENIED_ERRORS = [{"reason": "accessDenied", "message": TABLE_DENIED_MESSAGE}]

PROJECTS = BqProjects(billing="billing-proj", data="data-proj")
TOKENS = {"u1": ("token-of-u1", 1), "u2": ("token-of-u2", 7)}


class _FakeServiceAccess:
    projects = PROJECTS

    def client(self):  # pragma: no cover - must never be called
        raise AssertionError("service client must never be used for passthrough")

    def duckdb_session(self):  # pragma: no cover - must never be called
        raise AssertionError("service DuckDB session must never be used for passthrough")


@pytest.fixture
def wired(monkeypatch):
    calls: list[str] = []

    def _resolve(user):
        return PassthroughHuman(user_id=user["id"], email=f"{user['id']}@example.com")

    def _token(user_id, connection_key="bigquery"):
        calls.append(user_id)
        assert connection_key == "bigquery"
        return TOKENS[user_id]

    monkeypatch.setattr(sa_bq, "resolve_passthrough_human", _resolve)
    monkeypatch.setattr(sa_bq, "get_valid_access_token", _token)
    monkeypatch.setattr(sa_bq, "get_bq_access", lambda: _FakeServiceAccess())
    return calls


def _user(uid):
    return {"id": uid, "email": f"{uid}@example.com", "kind": "human"}


def test_user_bq_access_is_per_credential(wired):
    a1 = sa_bq.user_bq_access(_user("u1"), session_id=None)
    a2 = sa_bq.user_bq_access(_user("u2"), session_id=None)
    assert isinstance(a1, BqAccess) and isinstance(a2, BqAccess)
    assert a1.projects == PROJECTS

    c1, c2 = a1.client(), a2.client()
    assert c1._credentials.token == "token-of-u1"
    assert c2._credentials.token == "token-of-u2"
    assert c1.project == "billing-proj"
    assert c1._credentials.quota_project_id == "billing-proj"

    a1b = sa_bq.user_bq_access(_user("u1"), session_id=None)
    assert a1b is not a1
    assert a1b.client() is not c1
    assert a1.client() is not c1
    assert wired == ["u1", "u2", "u1"]

    assert a1.user_id == "u1"
    assert a2.credential_generation == 7


def test_duckdb_session_is_refused(wired):
    access = sa_bq.user_bq_access(_user("u1"), session_id=None)
    with pytest.raises(SourceAccessRefusal) as ei, access.duckdb_session():
        pytest.fail("a passthrough DuckDB session must never be handed out")
    assert ei.value.reason == "passthrough_path_unsupported"
    assert ei.value.user_id == "u1"


def test_principal_refusal_propagates_before_any_token_lookup(monkeypatch):
    def _refuse(user):
        raise SourceAccessRefusal("principal_unresolvable")

    def _token(*a, **k):  # pragma: no cover - must never be called
        raise AssertionError("token lookup after a principal refusal")

    monkeypatch.setattr(sa_bq, "resolve_passthrough_human", _refuse)
    monkeypatch.setattr(sa_bq, "get_valid_access_token", _token)
    monkeypatch.setattr(sa_bq, "get_bq_access", lambda: _FakeServiceAccess())
    with pytest.raises(SourceAccessRefusal) as ei:
        sa_bq.user_bq_access(_user("u1"), session_id=None)
    assert ei.value.reason == "principal_unresolvable"


def test_credential_refusal_propagates_untouched(wired, monkeypatch):
    def _missing(user_id, connection_key="bigquery"):
        raise SourceAccessRefusal("credential_missing", user_id=user_id)

    claims: list[str | None] = []
    monkeypatch.setattr(sa_bq, "get_valid_access_token", _missing)
    monkeypatch.setattr(sa_bq, "claim_private", lambda session_id, person: claims.append(session_id))
    with pytest.raises(SourceAccessRefusal) as ei:
        sa_bq.user_bq_access(_user("u1"), session_id="s1")
    assert ei.value.reason == "credential_missing"
    assert ei.value.user_id == "u1"
    assert claims == []


def test_unconfigured_bigquery_is_not_configured_error(wired, monkeypatch):
    class _Unconfigured(_FakeServiceAccess):
        projects = BqProjects(billing="", data="")

    monkeypatch.setattr(sa_bq, "get_bq_access", lambda: _Unconfigured())
    with pytest.raises(BqAccessError) as ei:
        sa_bq.user_bq_access(_user("u1"), session_id=None)
    assert ei.value.kind == "not_configured"
    assert wired == []


def test_policy_tag_denial_maps_to_protected_in_source():
    exc = gexc.Forbidden(POLICY_TAG_MESSAGE, errors=POLICY_TAG_ERRORS)
    refusal = sa_bq.map_bigquery_error(exc, object_hint="hr.v_employees", user_id="u1")
    assert isinstance(refusal, SourceAccessRefusal)
    assert refusal.reason == "protected_in_source"
    assert refusal.status_code == 403
    assert refusal.user_id == "u1"
    detail = refusal.to_detail()
    assert detail["columns"] == ["ssn"]
    assert detail["source_columns"] == ["example-project.src_hr.employees.ssn"]
    assert detail["object"] == "hr.v_employees"


def test_policy_tag_denial_without_hint_names_the_source_table():
    exc = gexc.Forbidden(POLICY_TAG_MESSAGE, errors=POLICY_TAG_ERRORS)
    detail = sa_bq.map_bigquery_error(exc).to_detail()
    assert detail["object"] == "example-project.src_hr.employees"
    assert detail["columns"] == ["ssn"]


def test_table_denial_maps_to_protected_in_source_with_object():
    exc = gexc.Forbidden(TABLE_DENIED_MESSAGE, errors=TABLE_DENIED_ERRORS)
    refusal = sa_bq.map_bigquery_error(exc, object_hint="restricted.audit_log")
    assert refusal.reason == "protected_in_source"
    detail = refusal.to_detail()
    assert detail["object"] == "example-project:dv_restricted.v_audit_log"
    assert "columns" not in detail


def test_unparseable_access_denied_still_refuses_without_columns():
    exc = gexc.Forbidden("Access Denied: something new and unexpected", errors=[{"reason": "accessDenied"}])
    detail = sa_bq.map_bigquery_error(exc, object_hint="ds.t").to_detail()
    assert detail["reason"] == "protected_in_source"
    assert detail["object"] == "ds.t"
    assert "columns" not in detail


def test_access_denied_with_odd_errors_payload_never_raises():
    exc = gexc.Forbidden(
        "Access Denied: x", errors=[None, "junk", {"reason": 5}, {"reason": "accessDenied", "message": 7}]
    )
    refusal = sa_bq.map_bigquery_error(exc)
    assert refusal is not None and refusal.reason == "protected_in_source"
    assert "object" not in refusal.to_detail()


@pytest.mark.parametrize("reason", ["quotaExceeded", "rateLimitExceeded"])
def test_quota_and_rate_403_are_source_unavailable(reason):
    exc = gexc.Forbidden(f"Exceeded rate limits: {reason}", errors=[{"reason": reason, "message": "limit"}])
    refusal = sa_bq.map_bigquery_error(exc)
    assert refusal.reason == "source_unavailable"
    assert refusal.status_code == 502


@pytest.mark.parametrize("reason", ["billingNotEnabled", "responseTooLarge", "accessDeniedButNot", ""])
def test_other_403_reasons_are_not_protected_in_source(reason):
    exc = gexc.Forbidden("Access Denied: billing is off", errors=[{"reason": reason, "message": "x"}])
    assert sa_bq.map_bigquery_error(exc) is None


def test_too_many_requests_is_source_unavailable():
    exc = gexc.TooManyRequests("slow down", errors=[{"reason": "rateLimitExceeded"}])
    assert sa_bq.map_bigquery_error(exc).reason == "source_unavailable"


def test_unauthorized_maps_to_credential_expired():
    exc = gexc.Unauthorized("Request had invalid authentication credentials.", errors=[{"reason": "authError"}])
    refusal = sa_bq.map_bigquery_error(exc, user_id="u1")
    assert refusal.reason == "credential_expired"
    assert refusal.user_id == "u1"


def test_refresh_error_maps_to_credential_expired():
    from google.auth.exceptions import RefreshError

    assert sa_bq.map_bigquery_error(RefreshError("invalid_grant")).reason == "credential_expired"


@pytest.mark.parametrize(
    "exc",
    [
        gexc.ServiceUnavailable("backend down"),
        gexc.InternalServerError("oops"),
        gexc.BadGateway("bad gw"),
        gexc.GatewayTimeout("timeout"),
    ],
)
def test_server_side_failures_are_source_unavailable(exc):
    assert sa_bq.map_bigquery_error(exc).reason == "source_unavailable"


def test_transport_errors_are_source_unavailable():
    import requests
    from google.auth.exceptions import TransportError

    assert sa_bq.map_bigquery_error(TransportError("dns")).reason == "source_unavailable"
    assert sa_bq.map_bigquery_error(requests.exceptions.ConnectionError("reset")).reason == "source_unavailable"
    assert sa_bq.map_bigquery_error(requests.exceptions.Timeout("slow")).reason == "source_unavailable"


def test_unrelated_400_is_none():
    exc = gexc.BadRequest("Syntax error: Unexpected keyword FROM at [1:8]", errors=[{"reason": "invalidQuery"}])
    assert sa_bq.map_bigquery_error(exc) is None


def test_unknown_exception_is_none():
    assert sa_bq.map_bigquery_error(ValueError("nope")) is None
    assert sa_bq.map_bigquery_error(gexc.NotFound("Not found: Table x")) is None


def test_wrapped_error_is_found_through_the_exception_chain():
    original = gexc.Forbidden(TABLE_DENIED_MESSAGE, errors=TABLE_DENIED_ERRORS)
    try:
        try:
            raise original
        except gexc.Forbidden as exc:
            raise BqAccessError("bq_forbidden", "forbidden") from exc
    except BqAccessError as wrapped:
        refusal = sa_bq.map_bigquery_error(wrapped)
    assert refusal.reason == "protected_in_source"
    assert refusal.to_detail()["object"] == "example-project:dv_restricted.v_audit_log"


def test_self_referencing_chain_does_not_loop():
    a = ValueError("a")
    b = ValueError("b")
    a.__context__ = b
    b.__context__ = a
    assert sa_bq.map_bigquery_error(a) is None


BYTES_BILLED_MESSAGE = "Query exceeded limit for bytes billed: 1. 10485760 or higher required."


class _FakeRows:
    def __init__(self, table):
        self.table = table
        self.to_arrow_kwargs: list[dict] = []

    def to_arrow(self, **kwargs):
        self.to_arrow_kwargs.append(kwargs)
        return self.table


class _FakeJob:
    job_id = "job-123"
    total_bytes_processed = 4096
    total_bytes_billed = 10485760

    def __init__(self, table):
        self.rows = _FakeRows(table)
        self.result_kwargs: list[dict] = []
        self.cancelled = False

    def result(self, **kwargs):
        self.result_kwargs.append(kwargs)
        return self.rows

    def to_arrow(self, **kwargs):  # pragma: no cover - the executor reads rows via result()
        return self.rows.to_arrow(**kwargs)

    def cancel(self):
        self.cancelled = True


class _FakeClient:
    def __init__(self, table=None, query_exc=None):
        import pyarrow as pa

        self.table = table if table is not None else pa.table({"x": [1, 2]})
        self.query_exc = query_exc
        self.calls: list[tuple[str, dict]] = []
        self.job: _FakeJob | None = None

    def query(self, sql, **kwargs):
        self.calls.append((sql, kwargs))
        if kwargs.get("api_method") != "QUERY":
            raise AssertionError("jobs.insert is refused for a read-only user token")
        if self.query_exc is not None:
            raise self.query_exc
        self.job = _FakeJob(self.table)
        return self.job


@pytest.fixture
def access_with(wired):

    def _build(client) -> BqAccess:
        access = sa_bq.user_bq_access(_user("u1"), session_id=None)
        access._client_factory = lambda _p: client
        return access

    return _build


def test_executor_uses_jobs_query_and_returns_job_info(access_with):
    client = _FakeClient()
    table, info = sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1", location="EU")
    assert table.num_rows == 2
    ((sql, kwargs),) = client.calls
    assert sql == "SELECT 1"
    assert kwargs["api_method"] == "QUERY"
    assert kwargs["location"] == "EU"
    assert kwargs["job_config"].maximum_bytes_billed is None
    assert info == {"bq_job_id": "job-123", "bytes_scanned": 4096, "bytes_billed": 10485760}
    assert client.job.rows.to_arrow_kwargs == [{"create_bqstorage_client": False}]


def test_executor_sets_maximum_bytes_billed_labels_and_parameters(access_with):
    from google.cloud import bigquery

    client = _FakeClient()
    params = [bigquery.ScalarQueryParameter("user_email", "STRING", "u1@example.com")]
    sa_bq.run_user_query_to_arrow(
        access_with(client),
        "SELECT * FROM t WHERE owner = @user_email",
        labels={"agnes_surface": "query"},
        query_parameters=params,
        max_bytes_billed=10485760,
    )
    cfg = client.calls[0][1]["job_config"]
    assert cfg.maximum_bytes_billed == 10485760
    assert cfg.labels == {"agnes_surface": "query"}
    assert cfg.query_parameters == params


def test_executor_location_defaults_to_instance_config(monkeypatch, access_with):
    import app.instance_config as ic

    monkeypatch.setattr(
        ic, "get_value", lambda *keys, **kw: "us-central1" if keys == ("data_source", "bigquery", "location") else None
    )
    client = _FakeClient()
    sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1")
    assert client.calls[0][1]["location"] == "us-central1"


def test_executor_timeout_binds_job_and_wait(access_with):
    client = _FakeClient()
    sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1", timeout_s=2.5)
    assert int(client.calls[0][1]["job_config"].job_timeout_ms) == 2500
    assert client.job.result_kwargs == [{"timeout": 2.5}]


def test_executor_timeout_cancels_and_raises(monkeypatch, access_with):
    from connectors.bigquery.access import BqQueryTimeout

    client = _FakeClient()
    real_query = client.query

    def _query(sql, **kwargs):
        job = real_query(sql, **kwargs)

        def _slow(**_kw):
            raise TimeoutError

        job.result = _slow
        return job

    client.query = _query
    with pytest.raises(BqQueryTimeout):
        sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1", timeout_s=1)
    assert client.job.cancelled


def test_executor_propagates_bigquery_errors_unchanged(access_with):
    exc = gexc.Forbidden(TABLE_DENIED_MESSAGE, errors=TABLE_DENIED_ERRORS)
    client = _FakeClient(query_exc=exc)
    with pytest.raises(gexc.Forbidden) as ei:
        sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1")
    assert ei.value is exc


def test_executor_on_real_client_calls_jobs_query(wired, monkeypatch):
    access = sa_bq.user_bq_access(_user("u1"), session_id=None)
    client = access.client()
    paths: list[str] = []

    def _call_api(retry, span_name=None, span_attributes=None, job_ref=None, headers=None, **kwargs):
        paths.append(kwargs.get("path", ""))
        raise gexc.ServiceUnavailable("stop here")

    monkeypatch.setattr(client, "_call_api", _call_api)
    monkeypatch.setattr(access, "client", lambda: client)
    with pytest.raises(gexc.ServiceUnavailable):
        sa_bq.run_user_query_to_arrow(access, "SELECT 1", location="US")
    assert paths and all(p.endswith("/queries") for p in paths)
    assert not any(p.endswith("/jobs") for p in paths)


def test_bytes_billed_limit_maps_to_none():
    exc = gexc.BadRequest(
        BYTES_BILLED_MESSAGE, errors=[{"reason": "bytesBilledLimitExceeded", "message": BYTES_BILLED_MESSAGE}]
    )
    assert sa_bq.map_bigquery_error(exc) is None
    exc403 = gexc.Forbidden(BYTES_BILLED_MESSAGE, errors=[{"reason": "bytesBilledLimitExceeded"}])
    assert sa_bq.map_bigquery_error(exc403) is None


class _StatslessJob(_FakeJob):
    job_id = "job-456"
    location = "US"
    total_bytes_processed = None
    total_bytes_billed = None


class _ReloadingClient(_FakeClient):
    def __init__(self, get_job_exc=None):
        super().__init__()
        self.get_job_calls: list[tuple[str, dict]] = []
        self.get_job_exc = get_job_exc

    def query(self, sql, **kwargs):
        self.calls.append((sql, kwargs))
        assert kwargs.get("api_method") == "QUERY"
        self.job = _StatslessJob(self.table)
        return self.job

    def get_job(self, job_id, **kwargs):
        self.get_job_calls.append((job_id, kwargs))
        if self.get_job_exc is not None:
            raise self.get_job_exc

        class _Loaded:
            total_bytes_processed = 52428800
            total_bytes_billed = 52428800

        return _Loaded()


def test_bytes_are_read_from_the_job_after_result(access_with):
    client = _FakeClient()
    real_query = client.query

    def _query(sql, **kwargs):
        job = real_query(sql, **kwargs)
        job.total_bytes_processed = None
        job.total_bytes_billed = None
        real_result = job.result

        def _result(**kw):
            job.total_bytes_processed = 777
            job.total_bytes_billed = 10485760
            return real_result(**kw)

        job.result = _result
        return job

    client.query = _query
    _, info = sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1", location="US")
    assert info == {"bq_job_id": "job-123", "bytes_scanned": 777, "bytes_billed": 10485760}


def test_missing_bytes_are_reloaded_with_jobs_get(access_with):
    client = _ReloadingClient()
    _, info = sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1", location="EU")
    assert client.get_job_calls == [("job-456", {"location": "US"})]
    assert info == {"bq_job_id": "job-456", "bytes_scanned": 52428800, "bytes_billed": 52428800}


def test_failed_reload_keeps_the_result_and_leaves_bytes_empty(access_with):
    client = _ReloadingClient(get_job_exc=gexc.ServiceUnavailable("jobs.get down"))
    table, info = sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1")
    assert table.num_rows == 2
    assert info == {"bq_job_id": "job-456", "bytes_scanned": None, "bytes_billed": None}


def test_present_bytes_are_not_reloaded(access_with):
    client = _FakeClient()
    client.get_job = lambda *a, **k: pytest.fail("jobs.get when statistics are already present")
    _, info = sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1", location="US")
    assert info["bytes_scanned"] == 4096


def test_table_denial_hint_names_the_table_not_columns():
    exc = gexc.Forbidden(TABLE_DENIED_MESSAGE, errors=TABLE_DENIED_ERRORS)
    hint = sa_bq.map_bigquery_error(exc).to_detail()["hint"]
    assert "example-project:dv_restricted.v_audit_log" in hint
    assert "column" not in hint.lower()
    assert "access" in hint.lower()


def test_column_denial_keeps_the_column_hint():
    exc = gexc.Forbidden(POLICY_TAG_MESSAGE, errors=POLICY_TAG_ERRORS)
    hint = sa_bq.map_bigquery_error(exc).to_detail()["hint"]
    assert "columns" in hint.lower()
    assert hint == SourceAccessRefusal("protected_in_source").to_detail()["hint"]


JOBS_CREATE_MESSAGE = (
    "Access Denied: Project billing-proj: User does not have bigquery.jobs.create permission in project billing-proj."
)
READSESSIONS_MESSAGE = (
    "request failed: the user does not have 'bigquery.readsessions.create' permission for 'projects/billing-proj'"
)


def test_missing_jobs_create_names_the_billing_project_and_role():
    exc = gexc.Forbidden(JOBS_CREATE_MESSAGE, errors=[{"reason": "accessDenied", "message": JOBS_CREATE_MESSAGE}])
    refusal = sa_bq.map_bigquery_error(exc, object_hint="ds.some_table")
    assert refusal.reason == "protected_in_source"
    detail = refusal.to_detail()
    assert detail["object"] == "billing-proj"
    assert detail["required_role"] == "roles/bigquery.jobUser"
    assert "columns" not in detail
    assert "roles/bigquery.jobUser" in detail["hint"]
    assert "billing-proj" in detail["hint"]
    assert "column" not in detail["hint"].lower()


def test_missing_readsessions_create_names_the_read_session_role():
    exc = gexc.PermissionDenied(READSESSIONS_MESSAGE)
    detail = sa_bq.map_bigquery_error(exc).to_detail()
    assert detail["reason"] == "protected_in_source"
    assert detail["object"] == "billing-proj"
    assert detail["required_role"] == "roles/bigquery.readSessionUser"
    assert "roles/bigquery.readSessionUser" in detail["hint"]


SERVICEUSAGE_MESSAGE = (
    "403 POST https://bigquery.googleapis.com/bigquery/v2/projects/billing-proj/jobs?prettyPrint=false: "
    "Caller does not have required permission to use project billing-proj. Grant the caller the "
    "roles/serviceusage.serviceUsageConsumer role, or a custom role with the serviceusage.services.use "
    "permission, by visiting https://console.developers.google.com/iam-admin/iam/admin?project=billing-proj "
    "and then retry. Propagation of new permission may take a few minutes to take effect."
)


@pytest.mark.parametrize(
    "message",
    [SERVICEUSAGE_MESSAGE, "Permission 'serviceusage.services.use' denied on resource project billing-proj."],
)
def test_missing_serviceusage_on_the_quota_project_names_the_project_and_role(message):
    exc = gexc.Forbidden(message, errors=[{"reason": "forbidden", "message": message}])
    detail = sa_bq.map_bigquery_error(exc).to_detail()
    assert detail["reason"] == "protected_in_source"
    assert detail["object"] == "billing-proj"
    assert detail["required_role"] == "roles/serviceusage.serviceUsageConsumer"
    assert "billing-proj" in detail["hint"] and "roles/serviceusage.serviceUsageConsumer" in detail["hint"]


SCOPE_GRPC_MESSAGE = (
    'Request had insufficient authentication scopes. [reason: "ACCESS_TOKEN_SCOPE_INSUFFICIENT" '
    'domain: "googleapis.com" metadata { key: "service" value: "bigquerystorage.googleapis.com" } '
    'metadata { key: "method" value: "google.cloud.bigquery.storage.v1.BigQueryRead.CreateReadSession" }]'
)
SCOPE_REST_MESSAGE = "Request had insufficient authentication scopes."


def _assert_scope_refusal(refusal):
    assert refusal is not None
    assert refusal.reason == "source_unavailable"
    assert refusal.reason != "credential_expired"
    detail = refusal.to_detail()
    assert detail["connection"] == "bigquery"
    assert "scope" in detail["hint"].lower()
    assert "reconnect" not in detail["hint"].lower()


def test_scope_insufficient_grpc_maps_to_typed_refusal():
    exc = gexc.PermissionDenied(SCOPE_GRPC_MESSAGE)
    _assert_scope_refusal(sa_bq.map_bigquery_error(exc, user_id="u1"))


def test_scope_insufficient_rest_maps_to_typed_refusal():
    exc = gexc.Forbidden(
        SCOPE_REST_MESSAGE,
        errors=[{"reason": "insufficientPermissions", "message": SCOPE_REST_MESSAGE, "domain": "global"}],
        details=[],
    )
    _assert_scope_refusal(sa_bq.map_bigquery_error(exc))


def test_scope_insufficient_does_not_mark_the_credential_expired(wired, monkeypatch):
    rejected: list = []
    monkeypatch.setattr("src.source_access.credentials.invalidate_access_token", lambda *a, **k: rejected.append(a))
    access = sa_bq.user_bq_access(_user("u1"), session_id=None)
    refusal = sa_bq.map_user_bigquery_error(gexc.PermissionDenied(SCOPE_GRPC_MESSAGE), access)
    _assert_scope_refusal(refusal)
    assert rejected == []


def test_service_access_is_refused_without_any_client_call():
    def _no_client(_p):  # pragma: no cover - must never be called
        raise AssertionError("the service client was built")

    service = BqAccess(PROJECTS, client_factory=_no_client)
    with pytest.raises(SourceAccessRefusal) as ei:
        sa_bq.run_user_query_to_arrow(service, "SELECT 1")
    assert ei.value.reason == "passthrough_path_unsupported"


def test_suppressed_context_is_not_followed():
    try:
        try:
            raise gexc.Unauthorized("expired")
        except gexc.Unauthorized:
            raise RuntimeError("unrelated") from None
    except RuntimeError as exc:
        assert sa_bq.map_bigquery_error(exc) is None


def test_explicit_cause_is_followed():
    try:
        try:
            raise gexc.Unauthorized("expired")
        except gexc.Unauthorized as inner:
            raise RuntimeError("wrapped") from inner
    except RuntimeError as exc:
        assert sa_bq.map_bigquery_error(exc).reason == "credential_expired"


def test_unparseable_denial_without_object_gets_a_neutral_hint():
    exc = gexc.Forbidden("Access Denied: something new", errors=[{"reason": "accessDenied"}])
    detail = sa_bq.map_bigquery_error(exc).to_detail()
    assert "object" not in detail and "columns" not in detail
    assert "column" not in detail["hint"].lower()
    assert "access" in detail["hint"].lower()


def test_executor_bounds_the_jobs_query_http_wait(access_with):
    client = _FakeClient()
    sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1", timeout_s=3, location="US")
    assert client.calls[0][1]["timeout"] == 3


def test_results_never_open_a_storage_read_session(access_with, monkeypatch):
    from google.cloud import bigquery

    def _no_storage(*_a, **_k):
        raise AssertionError("passthrough must never build a BigQuery Storage Read client")

    monkeypatch.setattr(bigquery.Client, "_ensure_bqstorage_client", _no_storage)
    client = _FakeClient()
    table, _ = sa_bq.run_user_query_to_arrow(access_with(client), "SELECT 1", location="US")
    assert table.num_rows == 2
    assert client.job.rows.to_arrow_kwargs == [{"create_bqstorage_client": False}]
    assert len(client.calls) == 1


def test_real_row_iterator_downloads_over_rest_without_a_storage_client(wired, monkeypatch):
    from google.cloud import bigquery
    from google.cloud.bigquery.table import RowIterator

    def _no_storage(*_a, **_k):
        raise AssertionError("passthrough must never build a BigQuery Storage Read client")

    monkeypatch.setattr(bigquery.Client, "_ensure_bqstorage_client", _no_storage)
    access = sa_bq.user_bq_access(_user("u1"), session_id=None)
    real = access.client()
    schema = [bigquery.SchemaField("x", "INTEGER")]
    pages = iter([{"rows": [{"f": [{"v": "1"}]}], "pageToken": "p2"}, {"rows": [{"f": [{"v": "2"}]}]}])

    def _api_request(**_kw):
        return next(pages)

    rows = RowIterator(real, _api_request, "/projects/p/queries/j", schema, table="p.d.t", total_rows=2, page_size=1)

    class _Job:
        job_id = "j"
        total_bytes_processed = 1
        total_bytes_billed = 1

        def result(self, **_kw):
            return rows

    def _query(sql, **kwargs):
        assert kwargs["api_method"] == "QUERY"
        return _Job()

    monkeypatch.setattr(real, "query", _query)
    access._client_factory = lambda _p: real
    table, _ = sa_bq.run_user_query_to_arrow(access, "SELECT 1", location="US")
    assert table.column("x").to_pylist() == [1, 2]
