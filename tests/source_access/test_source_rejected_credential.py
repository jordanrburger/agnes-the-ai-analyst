from __future__ import annotations

import pytest

from tests.source_access.test_query_passthrough import _auth, passthrough  # noqa: F401
from tests.source_access.test_v2_passthrough import v2  # noqa: F401


class _Repo:
    def __init__(self, *, invalidates: bool = True):
        self.marked: list[tuple[str, str, int | None]] = []
        self.invalidated: list[tuple[str, str, int]] = []
        self.rejected_tokens: list[str] = []
        self.invalidates = invalidates

    def mark_expired(self, connection_key, user_id, *, expected_generation=None):
        self.marked.append((connection_key, user_id, expected_generation))
        return True

    def invalidate_access_token(self, connection_key, user_id, *, expected_generation, rejected_token):
        self.invalidated.append((connection_key, user_id, expected_generation))
        self.rejected_tokens.append(rejected_token)
        return self.invalidates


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

    assert repo.invalidated == [("bigquery", user_id, 1)]
    assert repo.rejected_tokens == [f"tok-{user_id}"]
    assert repo.marked == []
    [audit] = audits
    assert audit["action"] == credentials.AUDIT_CREDENTIAL_REJECTED
    assert audit["user_id"] == user_id
    assert audit["params"]["generation"] == 1
    assert audit["params"]["invalidated"] is True
    assert credentials._cooldown(("bigquery", user_id), 1) is None


def _assert_retry_answer(r):
    assert r.status_code == 502, r.text
    detail = r.json()["detail"]
    assert detail["reason"] == "source_unavailable"
    assert "run it again" in detail["hint"]


@pytest.mark.parametrize("make_exc", [_unauthorized, _refresh_error])
def test_query_auth_failure_renews_the_token_and_never_expires_the_credential(passthrough, rejected, make_exc):  # noqa: F811
    repo, audits = rejected
    passthrough.runner.exc = make_exc()

    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    _assert_retry_answer(r)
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
def test_sample_auth_failure_renews_the_token_and_never_expires_the_credential(v2, rejected, make_exc):  # noqa: F811
    repo, audits = rejected
    v2.runner.exc = make_exc()

    r = v2.client.get("/api/v2/sample/bq.fin.ue?n=5", headers=_auth(v2.seeded["admin_token"]))

    _assert_retry_answer(r)
    _assert_rejected(repo, audits, "admin1")


def test_a_refusal_raised_while_renewing_reaches_the_caller_unchanged(passthrough, rejected):  # noqa: F811
    from google.auth import exceptions as gauth_exc

    from src.source_access.refusals import SourceAccessRefusal

    repo, audits = rejected
    try:
        raise SourceAccessRefusal("credential_expired", connection="bigquery")
    except SourceAccessRefusal as refusal:
        wrapped = gauth_exc.RefreshError("credential_expired")
        wrapped.__cause__ = refusal
    passthrough.runner.exc = wrapped

    r = passthrough.client.post("/api/query", json={"sql": "SELECT * FROM ue"}, headers=_auth(passthrough.token))

    assert r.status_code == 403, r.text
    assert r.json()["detail"]["reason"] == "credential_expired"
    assert repo.invalidated == [] and repo.marked == [] and audits == []


def test_a_stale_rejection_touches_nothing_and_starts_no_cooldown(rejected):
    from src.source_access import credentials

    repo, audits = rejected
    repo.invalidates = False

    credentials.invalidate_access_token("admin1", "bigquery", generation=1, rejected_token="at-1", error="unauthorized")

    assert repo.invalidated == [("bigquery", "admin1", 1)]
    assert repo.marked == []
    assert len(audits) == 1
    assert credentials._cooldown(("bigquery", "admin1"), 1) is None


def test_a_failed_invalidation_does_not_raise(rejected, monkeypatch):
    from src.source_access import credentials

    repo, audits = rejected

    def _boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(repo, "invalidate_access_token", _boom)

    credentials.invalidate_access_token("admin1", "bigquery", generation=1, rejected_token="at-1", error="unauthorized")

    assert audits[0]["params"]["invalidated"] is False


def _active_row(generation: int) -> dict:
    from datetime import UTC, datetime, timedelta

    return {
        "status": "active",
        "access_token": f"at-{generation}",
        "refresh_token": "rt",
        "expires_at": datetime.now(UTC) + timedelta(minutes=30),
        "generation": generation,
    }


def test_a_revoked_cooldown_refuses_a_token_that_still_looks_valid(rejected):
    from src.source_access import credentials
    from src.source_access.refusals import SourceAccessRefusal

    repo, _audits = rejected
    repo.get = lambda connection_key, user_id: _active_row(1)
    credentials._start_cooldown(("bigquery", "admin1"), 1, revoked=True)

    with pytest.raises(SourceAccessRefusal) as refused:
        credentials.get_valid_access_token("admin1", connection_key="bigquery")
    assert refused.value.reason == "credential_expired"


def test_a_reconnected_credential_is_not_held_by_the_old_cooldown(rejected):
    from src.source_access import credentials

    repo, _audits = rejected
    credentials._start_cooldown(("bigquery", "admin1"), 1, revoked=True)
    repo.get = lambda connection_key, user_id: _active_row(2)

    assert credentials.get_valid_access_token("admin1", connection_key="bigquery") == ("at-2", 2)


def test_the_rejection_cooldown_ends(rejected, monkeypatch):
    from src.source_access import credentials

    repo, _audits = rejected
    repo.get = lambda connection_key, user_id: _active_row(1)
    credentials._start_cooldown(("bigquery", "admin1"), 1, revoked=True)
    later = credentials.time.monotonic() + credentials._COOLDOWN_S + 1
    monkeypatch.setattr(credentials.time, "monotonic", lambda: later)

    assert credentials.get_valid_access_token("admin1", connection_key="bigquery") == ("at-1", 1)


def test_a_transient_refresh_cooldown_keeps_serving_a_valid_token(rejected):
    from src.source_access import credentials

    repo, _audits = rejected
    repo.get = lambda connection_key, user_id: _active_row(1)
    credentials._start_cooldown(("bigquery", "admin1"), 1, revoked=False)

    assert credentials.get_valid_access_token("admin1", connection_key="bigquery") == ("at-1", 1)


def test_the_audit_records_whether_the_token_was_invalidated(rejected, monkeypatch):
    from src.source_access import credentials

    repo, audits = rejected
    credentials.invalidate_access_token("admin1", "bigquery", generation=1, rejected_token="at-1", error="unauthorized")
    repo.invalidates = False
    credentials.invalidate_access_token("admin1", "bigquery", generation=1, rejected_token="at-1", error="unauthorized")

    def _boom(*a, **k):
        raise RuntimeError("db down")

    monkeypatch.setattr(repo, "invalidate_access_token", _boom)
    credentials.invalidate_access_token("admin1", "bigquery", generation=1, rejected_token="at-1", error="unauthorized")

    assert [a["params"]["invalidated"] for a in audits] == [True, False, False]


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


def test_policied_read_rejection_renews_instead_of_expiring(passthrough, rejected):  # noqa: F811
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

    _assert_retry_answer(r)
    [call] = passthrough.runner.calls
    assert call["query_parameters"], "the policied path ran"
    _assert_rejected(repo, audits, "u_team_a")
