from __future__ import annotations

import pytest

from tests.source_access.test_query_passthrough import _auth, passthrough  # noqa: F401
from tests.source_access.test_v2_passthrough import v2  # noqa: F401


class _Repo:
    def __init__(self, *, marks: bool = True):
        self.marked: list[tuple[str, str, int | None]] = []
        self.marks = marks

    def mark_expired(self, connection_key, user_id, *, expected_generation=None):
        self.marked.append((connection_key, user_id, expected_generation))
        return self.marks


@pytest.fixture
def rejected(monkeypatch):
    from src.source_access import credentials

    credentials.reset_for_tests()
    repo = _Repo()
    audits: list[dict] = []
    monkeypatch.setattr(credentials, "_repo", lambda: repo)
    monkeypatch.setattr(credentials, "log_safe", lambda **kw: audits.append(kw))
    yield repo, audits
    credentials.reset_for_tests()


def _unauthorized():
    from google.api_core import exceptions as gexc

    return gexc.Unauthorized("Request had invalid authentication credentials.")


def _refresh_error():
    from google.auth import exceptions as gauth_exc

    return gauth_exc.RefreshError("invalid_grant: Token has been expired or revoked.")


def _forbidden():
    from google.api_core import exceptions as gexc

    return gexc.Forbidden(
        "Access Denied",
        errors=[
            {
                "reason": "accessDenied",
                "message": "Access Denied: Table p:fin.ue: User does not have permission to query table p:fin.ue.",
            }
        ],
    )


def _assert_rejected(repo, audits, user_id):
    from src.source_access import credentials

    assert repo.marked == [("bigquery", user_id, 1)]
    [audit] = audits
    assert audit["action"] == credentials.AUDIT_CREDENTIAL_REJECTED
    assert audit["user_id"] == user_id
    assert audit["params"]["generation"] == 1
    assert credentials._cooldown(("bigquery", user_id), 1) is True


@pytest.mark.parametrize("make_exc", [_unauthorized, _refresh_error])
def test_query_auth_failure_marks_the_credential_expired(passthrough, rejected, make_exc):  # noqa: F811
    repo, audits = rejected
    passthrough.runner.exc = make_exc()

    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "credential_expired"
    _assert_rejected(repo, audits, "admin1")


def test_query_access_denial_does_not_touch_the_credential(passthrough, rejected):  # noqa: F811
    repo, audits = rejected
    passthrough.runner.exc = _forbidden()

    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "protected_in_source"
    assert repo.marked == []
    assert audits == []


@pytest.mark.parametrize("make_exc", [_unauthorized, _refresh_error])
def test_sample_auth_failure_marks_the_credential_expired(v2, rejected, make_exc):  # noqa: F811
    repo, audits = rejected
    v2.runner.exc = make_exc()

    r = v2.client.get("/api/v2/sample/bq.fin.ue?n=5", headers=_auth(v2.seeded["admin_token"]))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "credential_expired"
    _assert_rejected(repo, audits, "admin1")


def test_a_reconnected_credential_is_not_expired_by_a_stale_rejection(rejected):
    from src.source_access import credentials

    repo, audits = rejected
    repo.marks = False

    credentials.reject_credential("admin1", "bigquery", generation=1, error="unauthorized")

    assert repo.marked == [("bigquery", "admin1", 1)]
    assert len(audits) == 1
    assert credentials._cooldown(("bigquery", "admin1"), 1) is True


def test_a_failed_mark_still_refuses(rejected, monkeypatch):
    from src.source_access import credentials

    repo, _audits = rejected

    def _boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(repo, "mark_expired", _boom)

    credentials.reject_credential("admin1", "bigquery", generation=1, error="unauthorized")

    assert credentials._cooldown(("bigquery", "admin1"), 1) is True


def _active_row(generation: int) -> dict:
    from datetime import UTC, datetime, timedelta

    return {
        "status": "active",
        "access_token": f"at-{generation}",
        "refresh_token": "rt",
        "expires_at": datetime.now(UTC) + timedelta(minutes=30),
        "generation": generation,
    }


def test_the_rejection_cooldown_refuses_a_token_that_still_looks_valid(rejected, monkeypatch):
    from src.source_access import credentials
    from src.source_access.refusals import SourceAccessRefusal

    repo, _audits = rejected
    repo.get = lambda connection_key, user_id: _active_row(1)

    def _boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(repo, "mark_expired", _boom)
    credentials.reject_credential("admin1", "bigquery", generation=1, error="unauthorized")

    with pytest.raises(SourceAccessRefusal) as refused:
        credentials.get_valid_access_token("admin1", connection_key="bigquery")
    assert refused.value.reason == "credential_expired"


def test_a_reconnected_credential_is_not_held_by_the_old_cooldown(rejected):
    from src.source_access import credentials

    repo, _audits = rejected
    credentials.reject_credential("admin1", "bigquery", generation=1, error="unauthorized")
    repo.get = lambda connection_key, user_id: _active_row(2)

    assert credentials.get_valid_access_token("admin1", connection_key="bigquery") == ("at-2", 2)


def test_the_rejection_cooldown_ends(rejected, monkeypatch):
    from src.source_access import credentials

    repo, _audits = rejected
    repo.get = lambda connection_key, user_id: _active_row(1)
    credentials.reject_credential("admin1", "bigquery", generation=1, error="unauthorized")
    later = credentials.time.monotonic() + credentials._COOLDOWN_S + 1
    monkeypatch.setattr(credentials.time, "monotonic", lambda: later)

    assert credentials.get_valid_access_token("admin1", connection_key="bigquery") == ("at-1", 1)


def test_a_transient_refresh_cooldown_keeps_serving_a_valid_token(rejected):
    from src.source_access import credentials

    repo, _audits = rejected
    repo.get = lambda connection_key, user_id: _active_row(1)
    credentials._start_cooldown(("bigquery", "admin1"), 1, revoked=False)

    assert credentials.get_valid_access_token("admin1", connection_key="bigquery") == ("at-1", 1)


def test_the_audit_records_whether_the_credential_was_marked(rejected, monkeypatch):
    from src.source_access import credentials

    repo, audits = rejected
    credentials.reject_credential("admin1", "bigquery", generation=1, error="unauthorized")
    repo.marks = False
    credentials.reject_credential("admin1", "bigquery", generation=1, error="unauthorized")

    def _boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(repo, "mark_expired", _boom)
    credentials.reject_credential("admin1", "bigquery", generation=1, error="unauthorized")

    assert [a["params"]["marked"] for a in audits] == [True, False, False]


def _too_many_requests():
    from google.api_core import exceptions as gexc

    return gexc.TooManyRequests("Quota exceeded", errors=[{"reason": "rateLimitExceeded", "message": "slow down"}])


def _server_error():
    from google.api_core import exceptions as gexc

    return gexc.InternalServerError("backend error", errors=[{"reason": "backendError", "message": "oops"}])


def _network_error():
    from google.auth import exceptions as gauth_exc

    return gauth_exc.TransportError("connection reset")


@pytest.mark.parametrize("make_exc", [_too_many_requests, _server_error, _network_error])
def test_unavailable_sources_leave_the_credential_untouched(passthrough, rejected, make_exc):  # noqa: F811
    repo, audits = rejected
    passthrough.runner.exc = make_exc()

    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 502, r.text
    assert r.json()["detail"]["reason"] == "source_unavailable"
    assert repo.marked == []
    assert audits == []


def test_policied_read_rejection_marks_the_credential_expired(passthrough, rejected):  # noqa: F811
    from app.auth.jwt import create_access_token
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository
    from src.repositories.users import UserRepository
    from tests.conftest import grant_table_via_package

    repo, audits = rejected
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
        registry.set_access_policy(
            "bq.fin.invoices",
            sql="SELECT * FROM invoices WHERE list_contains($user_groups, unit)",
            note="unit",
            updated_by="admin",
        )
        UserRepository(conn).create(id="u_team_a", email="team-a@example.com", name="Team A")
        grant_table_via_package(conn, "bq.fin.invoices", "u_team_a", group_name="TeamA")
    finally:
        conn.close()
    passthrough.runner.exc = _unauthorized()

    r = passthrough.client.post(
        "/api/query",
        json={"sql": "SELECT * FROM invoices"},
        headers=_auth(create_access_token("u_team_a", "team-a@example.com")),
    )

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "credential_expired"
    [call] = passthrough.runner.calls
    assert call["query_parameters"], "the policied path ran"
    _assert_rejected(repo, audits, "u_team_a")
