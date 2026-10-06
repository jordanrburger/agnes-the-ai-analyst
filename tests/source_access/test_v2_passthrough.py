from __future__ import annotations

import contextlib
from types import SimpleNamespace

import pyarrow as pa
import pytest

from tests.helpers.bigquery_mode import set_bigquery_connection_mode
from tests.source_access.test_query_passthrough import (
    DEFAULT_CAP,
    _auth,
    _BoomClientBqAccess,
    _chat_token,
    _fake_session,
    _register,
)

LOCAL_COPY_HINT = "Use `agnes query` — results from this source are not stored on your machine."


class _PerUserRunner:
    def __init__(self):
        self.calls: list[dict] = []
        self.job_info = {"bq_job_id": "job_s", "bytes_scanned": 4096, "bytes_billed": 10_485_760}
        self.exc: BaseException | None = None

    def __call__(self, bq, sql, **kwargs):
        from connectors.bigquery.delegated import UserBqAccess

        assert isinstance(bq, UserBqAccess), type(bq).__name__
        self.calls.append({"bq": bq, "sql": sql, **kwargs})
        if self.exc is not None:
            raise self.exc
        return pa.table({"owner": [bq.user_id, bq.user_id]}), dict(self.job_info)


class _Quota:
    def __init__(self):
        self.recorded: list[int] = []
        self.checked: list[str] = []

    def check_daily_budget(self, user, *a, **k):
        self.checked.append(user)

    def check_daily_estimates(self, *a, **k):
        return None

    def acquire(self, *a, **k):
        return contextlib.nullcontext()

    def record_bytes(self, user=None, n=0, **k):
        self.recorded.append(n)

    def record_estimate(self, *a, **k):
        return None


class _AuditRecorder:
    def __init__(self):
        self.rows: list[dict] = []

    def log(self, **kw):
        self.rows.append(kw)


@pytest.fixture
def v2(seeded_app, monkeypatch):
    import connectors.bigquery.delegated as sa_bq
    from app.api import v2_sample
    from app.api.v2_scan import get_bq_access

    v2_sample._sample_cache.clear()
    set_bigquery_connection_mode("passthrough")
    service = _BoomClientBqAccess()
    monkeypatch.setattr(sa_bq, "get_bq_access", lambda: service)
    seeded_app["client"].app.dependency_overrides[get_bq_access] = _BoomClientBqAccess

    token_calls: list[str] = []

    def _token(user_id, *, connection_key):
        assert connection_key == "bigquery"
        token_calls.append(user_id)
        return f"tok-{user_id}", 1

    monkeypatch.setattr(sa_bq, "get_valid_access_token", _token)
    claims: list[tuple[str | None, str]] = []
    monkeypatch.setattr(sa_bq, "claim_private", lambda session_id, person: claims.append((session_id, person.user_id)))

    def _forbidden(*a, **k):
        raise AssertionError("a service-identity BigQuery path ran in passthrough mode")

    monkeypatch.setattr("app.api.v2_sample._fetch_bq_sample", _forbidden)
    monkeypatch.setattr("app.api.v2_scan._run_bq_scan", _forbidden)
    monkeypatch.setattr("app.api.v2_scan._bq_dry_run_bytes", _forbidden)
    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", _forbidden, raising=False)
    monkeypatch.setattr("app.api.query.run_bq_query_to_arrow", _forbidden, raising=False)
    monkeypatch.setattr("connectors.bigquery.access.run_bq_query_to_arrow", _forbidden)

    runner = _PerUserRunner()
    monkeypatch.setattr(sa_bq, "run_user_query_to_arrow", runner)
    quota = _Quota()
    monkeypatch.setattr("app.api.v2_sample._build_quota_tracker", lambda: quota)
    monkeypatch.setattr("app.api.v2_scan._build_quota_tracker", lambda: quota)
    _register("bq.fin.ue", name="ue", source_table="ue")
    yield SimpleNamespace(
        client=seeded_app["client"],
        seeded=seeded_app,
        runner=runner,
        quota=quota,
        token_calls=token_calls,
        claims=claims,
        monkeypatch=monkeypatch,
    )
    v2_sample._sample_cache.clear()


def _sample(v2, token, n=5):
    return v2.client.get(f"/api/v2/sample/bq.fin.ue?n={n}", headers=_auth(token))


def test_sample_uses_user_client_and_no_duckdb(v2):
    r = _sample(v2, v2.seeded["admin_token"])

    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [{"owner": "admin1"}, {"owner": "admin1"}]
    [call] = v2.runner.calls
    assert call["bq"].user_id == "admin1"
    assert call["sql"] == "SELECT * FROM `test-data-prj.fin.ue` LIMIT 5"
    assert call["max_bytes_billed"] == DEFAULT_CAP
    assert v2.token_calls == ["admin1"]
    assert v2.quota.recorded == [4096]


def test_sample_cache_bypassed_in_passthrough(v2):
    from app.api import v2_sample

    analyst_token = _chat_token("sess_none")
    v2.monkeypatch.setattr("src.source_access.session_origin._get_session", lambda sid: _fake_session("session"))

    first = _sample(v2, v2.seeded["admin_token"])
    second = _sample(v2, analyst_token)
    third = _sample(v2, v2.seeded["admin_token"])

    assert [r.status_code for r in (first, second, third)] == [200, 200, 200], second.text
    assert first.json()["rows"][0]["owner"] == "admin1"
    assert second.json()["rows"][0]["owner"] == "analyst1"
    assert third.json()["rows"][0]["owner"] == "admin1"
    assert v2.claims == [(None, "admin1"), ("sess_none", "analyst1"), (None, "admin1")]
    assert len(v2.runner.calls) == 3
    assert v2_sample._sample_cache.get("bq.fin.ue|5") is None


def test_sample_audit_records_the_delegated_credential(v2):
    audit = _AuditRecorder()
    v2.monkeypatch.setattr("app.api.v2_sample.audit_repo", lambda: audit)

    r = _sample(v2, v2.seeded["admin_token"])

    assert r.status_code == 200, r.text
    [row] = audit.rows
    assert row["action"] == "catalog.sample"
    assert row["params"]["credential"] == "delegated"
    assert row["params"]["bq_job_id"] == "job_s"
    assert row["params"]["bytes_billed"] == 10_485_760


def test_sample_withheld_bytes_are_not_charged(v2):
    v2.runner.job_info = {"bq_job_id": "job_s", "bytes_scanned": None, "bytes_billed": None}

    r = _sample(v2, v2.seeded["admin_token"])

    assert r.status_code == 200, r.text
    assert v2.quota.recorded == []


def test_sample_in_an_agent_pat_session_is_refused(v2):
    v2.monkeypatch.setattr("src.source_access.session_origin._get_session", lambda sid: _fake_session("agent_pat"))
    audit = _AuditRecorder()
    v2.monkeypatch.setattr("app.api.v2_sample.audit_repo", lambda: audit)

    r = _sample(v2, _chat_token("sess_pat"))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "principal_unresolvable"
    assert v2.token_calls == []
    assert v2.runner.calls == []
    [row] = audit.rows
    assert row["result"] == "error.403"
    assert row["params"]["credential"] == "delegated"


def test_sample_without_credential_refuses(v2):
    from src.source_access.refusals import SourceAccessRefusal

    def _missing(user_id, *, connection_key):
        raise SourceAccessRefusal("credential_missing", user_id=user_id)

    v2.monkeypatch.setattr("connectors.bigquery.delegated.get_valid_access_token", _missing)

    r = _sample(v2, v2.seeded["admin_token"])

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "credential_missing"
    assert v2.runner.calls == []


def test_sample_access_denied_maps_to_protected_in_source(v2):
    from google.api_core.exceptions import Forbidden

    v2.runner.exc = Forbidden(
        "Access Denied: Table test-data-prj:fin.ue: User does not have permission",
        errors=[{"reason": "accessDenied", "message": "Access Denied: Table test-data-prj:fin.ue: no"}],
    )

    r = _sample(v2, v2.seeded["admin_token"])

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "protected_in_source"


def test_sample_bytes_billed_limit_maps_to_remote_scan_too_large(v2):
    from google.api_core.exceptions import BadRequest

    v2.runner.exc = BadRequest(
        "Query exceeded limit for bytes billed",
        errors=[{"reason": "bytesBilledLimitExceeded", "message": "Query exceeded limit for bytes billed"}],
    )

    r = _sample(v2, v2.seeded["admin_token"])

    assert r.status_code == 400, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "remote_scan_too_large"
    assert detail["limit_bytes"] == DEFAULT_CAP


def test_sample_daily_budget_is_checked_before_the_credential(v2):
    from app.api.v2_quota import QuotaExceededError

    def _exhausted(user, *a, **k):
        raise QuotaExceededError("daily_bytes", 10, 5, 60)

    v2.quota.check_daily_budget = _exhausted

    r = _sample(v2, v2.seeded["admin_token"])

    assert r.status_code == 429, r.text
    assert r.json()["detail"]["reason"] == "daily_byte_cap_exceeded"
    assert v2.token_calls == []


def test_sample_refused_by_the_daily_budget_is_not_audited_as_delegated(v2):
    from app.api.v2_quota import QuotaExceededError

    def _exhausted(user, *a, **k):
        raise QuotaExceededError("daily_bytes", 10, 5, 60)

    v2.quota.check_daily_budget = _exhausted
    audit = _AuditRecorder()
    v2.monkeypatch.setattr("app.api.v2_sample.audit_repo", lambda: audit)

    r = _sample(v2, v2.seeded["admin_token"])

    assert r.status_code == 429, r.text
    [row] = audit.rows
    assert row["result"] == "error.429"
    assert "credential" not in row["params"]


def test_sample_is_bounded_by_the_bigquery_query_timeout(v2):
    from app import instance_config

    real = instance_config.get_value

    def _get_value(*keys, default=None):
        if keys == ("data_source", "bigquery", "query_timeout_ms"):
            return 45_000
        return real(*keys, default=default)

    v2.monkeypatch.setattr(instance_config, "get_value", _get_value)

    r = _sample(v2, v2.seeded["admin_token"])

    assert r.status_code == 200, r.text
    [call] = v2.runner.calls
    assert call["timeout_s"] == 45.0


def test_sample_past_the_bigquery_query_timeout_answers_504(v2):
    from connectors.bigquery.access import BqQueryTimeout

    v2.runner.exc = BqQueryTimeout(45.0)

    r = _sample(v2, v2.seeded["admin_token"])

    assert r.status_code == 504, r.text
    assert r.json()["detail"]["reason"] == "remote_query_timeout"
    assert v2.quota.recorded == []


def test_materialized_bigquery_sample_never_uses_the_delegated_credential(v2):
    _register("bq.fin.mat", name="mat", source_table="mat", query_mode="materialized")

    r = v2.client.get("/api/v2/sample/bq.fin.mat?n=5", headers=_auth(v2.seeded["admin_token"]))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "passthrough_path_unsupported"
    assert v2.token_calls == []
    assert v2.runner.calls == []


@pytest.mark.parametrize(
    "body",
    [{"table_id": "bq.fin.ue"}, {"table_id": "bq.fin.ue", "from_query": "SELECT * FROM ue"}],
    ids=["table", "from_query"],
)
def test_scan_refused_local_copy_forbidden(v2, body):
    r = v2.client.post("/api/v2/scan", json=body, headers=_auth(v2.seeded["admin_token"]))

    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "local_copy_forbidden"
    assert detail["connection"] == "bigquery"
    assert detail["hint"] == LOCAL_COPY_HINT
    assert v2.token_calls == []
    assert v2.runner.calls == []
    assert v2.quota.recorded == []


@pytest.mark.parametrize(
    "body",
    [{"table_id": "bq.fin.ue"}, {"table_id": "bq.fin.ue", "from_query": "SELECT * FROM ue"}],
    ids=["table", "from_query"],
)
def test_scan_refused_in_an_agent_pat_session_before_the_credential(v2, body):
    v2.monkeypatch.setattr("src.source_access.session_origin._get_session", lambda sid: _fake_session("agent_pat"))

    r = v2.client.post("/api/v2/scan", json=body, headers=_auth(_chat_token("sess_pat")))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "local_copy_forbidden"
    assert v2.token_calls == []
    assert v2.runner.calls == []


def test_scan_refusal_is_audited(v2):
    audit = _AuditRecorder()
    v2.monkeypatch.setattr("app.api.v2_scan.audit_repo", lambda: audit)

    r = v2.client.post("/api/v2/scan", json={"table_id": "bq.fin.ue"}, headers=_auth(v2.seeded["admin_token"]))

    assert r.status_code == 403, r.text
    [row] = audit.rows
    assert row["action"] == "snapshot.create"
    assert row["result"] == "error.403"
    assert row["params"]["error"] == "local_copy_forbidden"


def test_estimate_refused_local_copy_forbidden(v2):
    audit = _AuditRecorder()
    v2.monkeypatch.setattr("app.api.v2_scan.audit_repo", lambda: audit)

    r = v2.client.post("/api/v2/scan/estimate", json={"table_id": "bq.fin.ue"}, headers=_auth(v2.seeded["admin_token"]))

    assert r.status_code == 403, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "local_copy_forbidden"
    assert detail["hint"] == LOCAL_COPY_HINT
    assert v2.token_calls == []
    assert v2.runner.calls == []
    [row] = audit.rows
    assert row["action"] == "snapshot.estimate"
    assert row["params"]["error"] == "local_copy_forbidden"


def test_scan_of_a_local_table_is_not_refused_in_passthrough(v2):
    _register("loc_orders", name="orders", source_type="keboola", bucket="bkt", query_mode="local")

    r = v2.client.post("/api/v2/scan", json={"table_id": "loc_orders"}, headers=_auth(v2.seeded["admin_token"]))

    assert r.status_code == 404, r.text
    assert v2.token_calls == []


def test_service_mode_sample_still_cached(seeded_app, monkeypatch):
    from app.api import v2_sample
    from app.api.v2_sample import get_bq_access

    v2_sample._sample_cache.clear()
    set_bigquery_connection_mode("service")
    seeded_app["client"].app.dependency_overrides[get_bq_access] = _BoomClientBqAccess
    fetches: list[str] = []

    def _service_fetch(bq, dataset, table, n, *, project=None):
        fetches.append(f"{dataset}.{table}")
        return [{"owner": "service"}]

    monkeypatch.setattr("app.api.v2_sample._fetch_bq_sample", _service_fetch)

    def _no_user_runner(*a, **k):
        raise AssertionError("the user executor ran in service mode")

    monkeypatch.setattr("connectors.bigquery.delegated.run_user_query_to_arrow", _no_user_runner)
    _register("bq.fin.ue", name="ue", source_table="ue")
    try:
        first = seeded_app["client"].get("/api/v2/sample/bq.fin.ue?n=5", headers=_auth(seeded_app["admin_token"]))
        second = seeded_app["client"].get("/api/v2/sample/bq.fin.ue?n=5", headers=_auth(seeded_app["admin_token"]))
    finally:
        v2_sample._sample_cache.clear()

    assert first.status_code == 200, first.text
    assert second.json() == first.json()
    assert fetches == ["fin.ue"]


def test_sample_is_not_cacheable_in_passthrough():
    from app.api.v2_sample import _sample_is_cacheable

    assert _sample_is_cacheable(
        source_type="bigquery", query_mode="remote", has_access_policy=False, bigquery_passthrough=False
    )
    assert not _sample_is_cacheable(
        source_type="bigquery", query_mode="remote", has_access_policy=False, bigquery_passthrough=True
    )
