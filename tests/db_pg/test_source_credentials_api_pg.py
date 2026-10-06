from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest
import sqlalchemy as sa

from connectors.mcp.oauth_client import OAuthTokenError, TokenSet
from tests.helpers.bigquery_mode import set_bigquery_connection_mode

CONN = "bigquery"
BASE = "https://agnes.example.com"


class FakeGoogle:
    def __init__(self):
        self.exchanges: list[dict] = []
        self.revoked: list[str] = []
        self.claims = {"sub": "google-sub-1", "email": "analyst@test.com", "email_verified": True}
        self.exchange_error: Exception | None = None
        self.revoke_error: Exception | None = None
        self.claims_error: Exception | None = None
        self.refresh_token = "rt-secret-1"
        self.scopes = "openid email https://www.googleapis.com/auth/cloud-platform.read-only"

    def exchange_code(self, *, code, redirect_uri, code_verifier):
        self.exchanges.append({"code": code, "redirect_uri": redirect_uri, "code_verifier": code_verifier})
        if self.exchange_error:
            raise self.exchange_error
        return TokenSet("at-secret-1", self.refresh_token, 3599, self.scopes, id_token="idt")

    def id_token_claims(self, token_set):
        if self.claims_error:
            raise self.claims_error
        return dict(self.claims)

    def revoke(self, token):
        self.revoked.append(token)
        if self.revoke_error:
            raise self.revoke_error


@pytest.fixture
def env(seeded_app_both, monkeypatch):
    from cryptography.fernet import Fernet

    from app.secrets_vault import _reset_ephemeral_key_for_tests

    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    monkeypatch.setenv("PUBLIC_URL", BASE)
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.googleusercontent.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "csecret")

    from app.api import source_credentials as api
    from app.api.mcp_policy import reset_rate_buckets_for_tests
    from app.coordination.factory import reset_coordination_for_tests

    reset_rate_buckets_for_tests()
    reset_coordination_for_tests()
    google = FakeGoogle()
    monkeypatch.setattr(api.google_oauth, "exchange_code", google.exchange_code)
    monkeypatch.setattr(api.google_oauth, "id_token_claims", google.id_token_claims)
    monkeypatch.setattr(api.google_oauth, "revoke", google.revoke)
    audits: list[dict] = []
    monkeypatch.setattr(api, "log_safe", lambda **kw: audits.append(kw))
    yield {**seeded_app_both, "google": google, "audits": audits}
    reset_rate_buckets_for_tests()
    reset_coordination_for_tests()
    _reset_ephemeral_key_for_tests()


@pytest.fixture
def pg(env, state_backend):
    if state_backend != "pg":
        pytest.skip("the connect flow is Postgres-only (A3)")
    return env


def _hdr(token):
    return {"Authorization": f"Bearer {token}"}


def _analyst(e):
    return _hdr(e["analyst_token"])


def _start(e, headers=None):
    set_bigquery_connection_mode("passthrough")
    r = e["client"].get(
        f"/api/source-credentials/{CONN}/connect", headers=headers or _analyst(e), follow_redirects=False
    )
    assert r.status_code == 302, r.text
    return r.headers["location"]


def _state_of(location):
    return parse_qs(urlparse(location).query)["state"][0]


def _callback(e, params, headers=None):
    return e["client"].get(
        "/api/source-credentials/callback", params=params, headers=headers or _analyst(e), follow_redirects=False
    )


def _err(resp):
    assert resp.status_code == 303, resp.text
    loc = resp.headers["location"]
    assert loc.startswith("/me/connections?")
    return parse_qs(urlparse(loc).query).get("connect_error", [None])[0]


def _actions(e, action):
    return [a for a in e["audits"] if a["action"] == action]


def _assert_one_refusal(e, reason, user_id):
    rows = _actions(e, "source_access.connect_refused")
    assert len(rows) == 1, rows
    assert rows[0]["user_id"] == user_id
    assert rows[0]["params"] == {"connection": CONN, "reason": reason}
    assert rows[0]["resource"] == f"source_connection:{CONN}"


def _flows_count():
    from src.db_pg import get_engine

    with get_engine().connect() as c:
        return c.execute(sa.text("SELECT COUNT(*) FROM source_oauth_flows")).scalar()


def _stored(user_id="analyst1"):
    from src.repositories import source_user_credentials_repo

    return source_user_credentials_repo().get(CONN, user_id)


def test_connect_redirects_to_google_consent(pg):
    loc = _start(pg)
    parsed = urlparse(loc)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    qs = parse_qs(parsed.query)
    assert qs["redirect_uri"] == [f"{BASE}/api/source-credentials/callback"]
    assert qs["login_hint"] == ["analyst@test.com"]
    assert qs["code_challenge_method"] == ["S256"]
    assert qs["access_type"] == ["offline"]
    assert "cloud-platform.read-only" in qs["scope"][0]
    from app.auth.source_connect_state import verify_connect_state

    state = verify_connect_state(qs["state"][0])
    assert state["connection"] == CONN and state["user_id"] == "analyst1"
    assert _flows_count() == 1


def test_connect_path_matches_refusal_connect_url(pg, monkeypatch):
    monkeypatch.setenv("AGNES_BASE_URL", BASE)
    from src.source_access.refusals import connect_url

    assert connect_url(CONN) == f"{BASE}/api/source-credentials/{CONN}/connect"


def _connect(e):
    return e["client"].get(f"/api/source-credentials/{CONN}/connect", headers=_analyst(e), follow_redirects=False)


def test_connect_on_an_instance_without_passthrough_parks_nothing(pg):
    r = _connect(pg)
    assert _err(r) == "passthrough_not_enabled"
    assert _flows_count() == 0
    assert pg["google"].exchanges == []


def test_connect_while_the_modes_are_unresolvable_parks_nothing(pg, monkeypatch):
    from app.api import source_credentials as api
    from src.source_access.refusals import EnforcementUnresolvable

    def _unreadable():
        raise EnforcementUnresolvable("registry_unreadable")

    monkeypatch.setattr(api, "any_bigquery_passthrough", _unreadable)
    assert _err(_connect(pg)) == "enforcement_unresolvable"
    assert _flows_count() == 0


def test_the_connect_rate_limit_is_shared_across_replicas(pg):
    from app.api.mcp_policy import reset_rate_buckets_for_tests

    set_bigquery_connection_mode("passthrough")
    for _ in range(6):
        assert _connect(pg).status_code == 302
        reset_rate_buckets_for_tests()
    assert _err(_connect(pg)) == "rate_limited"
    assert _flows_count() == 6


def test_connect_unauthenticated_bounces_through_login(pg):
    r = pg["client"].get(f"/api/source-credentials/{CONN}/connect", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"] == "/login?next=%2Fapi%2Fsource-credentials%2Fbigquery%2Fconnect"


def test_connect_unknown_connection_is_404(pg):
    r = pg["client"].get("/api/source-credentials/snowflake/connect", headers=_analyst(pg), follow_redirects=False)
    assert r.status_code == 404


def test_connect_without_public_url_lands_on_banner(pg, monkeypatch):
    monkeypatch.delenv("PUBLIC_URL", raising=False)
    monkeypatch.delenv("AGNES_BASE_URL", raising=False)
    monkeypatch.delenv("SERVER_URL", raising=False)
    set_bigquery_connection_mode("passthrough")
    r = pg["client"].get(f"/api/source-credentials/{CONN}/connect", headers=_analyst(pg), follow_redirects=False)
    assert _err(r) == "public_url_unset"
    assert _flows_count() == 0


def test_connect_refuses_service_account(pg):
    from app.api.tokens import CreateTokenRequest, mint_pat
    from src.repositories import users_repo

    users_repo().create_service_account(id="svc-1", email="bot@service.local", name="Bot")
    token = mint_pat("svc-1", "bot@service.local", CreateTokenRequest(name="t")).token
    r = pg["client"].get(f"/api/source-credentials/{CONN}/connect", headers=_hdr(token), follow_redirects=False)
    assert _err(r) == "principal_unresolvable"
    assert _flows_count() == 0


def test_callback_happy_path_stores_encrypted_credential(pg):
    state = _state_of(_start(pg))
    r = _callback(pg, {"code": "auth-code", "state": state})
    assert r.status_code == 303
    assert r.headers["location"] == "/me/connections?connected=bigquery"

    ex = pg["google"].exchanges[0]
    assert ex["code"] == "auth-code"
    assert ex["redirect_uri"] == f"{BASE}/api/source-credentials/callback"
    assert ex["code_verifier"]

    row = _stored()
    assert row["access_token"] == "at-secret-1"
    assert row["refresh_token"] == "rt-secret-1"
    assert row["subject"] == "google-sub-1"
    assert row["display_key"] == "analyst@test.com"
    assert row["status"] == "active"

    from src.db_pg import get_engine

    with get_engine().connect() as c:
        raw = c.execute(sa.text("SELECT access_token_enc, refresh_token_enc FROM source_user_credentials")).one()
    assert "at-secret-1" not in str(raw[0]) and "rt-secret-1" not in str(raw[1])

    connects = [a for a in pg["audits"] if a["action"] == "source_access.connect"]
    assert len(connects) == 1
    assert connects[0]["user_id"] == "analyst1"
    assert "secret" not in repr(connects[0])
    assert connects[0]["params"]["source"] == "connect"


def test_google_sign_in_stores_the_encrypted_credential_in_passthrough(pg, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from fastapi.testclient import TestClient

    import app.auth.group_sync as gs_mod
    import app.auth.providers.google as g_mod

    set_bigquery_connection_mode("passthrough")
    monkeypatch.setattr(g_mod, "is_available", lambda: True)
    monkeypatch.setattr(gs_mod, "fetch_user_groups", lambda email: [])
    token = {
        "access_token": "at-signin-1",
        "refresh_token": "rt-signin-1",
        "expires_in": 3599,
        "scope": "openid https://www.googleapis.com/auth/cloud-platform.read-only",
        "userinfo": {"sub": "google-sub-1", "email": "Analyst@test.com", "email_verified": True, "name": "A"},
    }
    monkeypatch.setattr(
        g_mod.oauth, "google", SimpleNamespace(authorize_access_token=AsyncMock(return_value=token)), raising=False
    )
    client = TestClient(pg["client"].app, follow_redirects=False)
    resp = client.get("/auth/google/callback?code=x&state=y")
    assert resp.status_code == 302, resp.text
    assert "error=" not in resp.headers["location"]

    row = _stored()
    assert row["access_token"] == "at-signin-1"
    assert row["refresh_token"] == "rt-signin-1"
    assert row["subject"] == "google-sub-1"
    assert row["status"] == "active"

    from src.db_pg import get_engine

    with get_engine().connect() as c:
        raw = c.execute(sa.text("SELECT access_token_enc, refresh_token_enc FROM source_user_credentials")).one()
    assert "at-signin-1" not in str(raw[0]) and "rt-signin-1" not in str(raw[1])
    connects = _actions(pg, "source_access.connect")
    assert len(connects) == 1
    assert connects[0]["user_id"] == "analyst1"
    assert connects[0]["params"]["source"] == "google_sign_in"


@pytest.mark.parametrize("scopes", ["openid email", None])
def test_a_callback_without_the_bigquery_scope_stores_nothing(pg, scopes):
    pg["google"].scopes = scopes
    state = _state_of(_start(pg))
    r = _callback(pg, {"code": "auth-code", "state": state})
    assert _err(r) == "scope_not_granted"
    assert _stored() is None
    _assert_one_refusal(pg, "scope_not_granted", "analyst1")
    assert not _actions(pg, "source_access.connect")


def test_a_callback_without_the_scope_leaves_an_existing_credential_untouched(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    pg["google"].scopes = "openid email"
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    assert _stored()["status"] == "active"


def test_the_scope_banner_tells_the_person_to_tick_the_box(pg):
    from app.api.source_credentials import SOURCE_CONNECT_ERROR_MESSAGES

    assert "BigQuery" in SOURCE_CONNECT_ERROR_MESSAGES["scope_not_granted"]
    assert "again" in SOURCE_CONNECT_ERROR_MESSAGES["scope_not_granted"]


def test_callback_accepts_email_case_insensitively(pg):
    pg["google"].claims["email"] = "Analyst@TEST.com"
    r = _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    assert r.headers["location"] == "/me/connections?connected=bigquery"


def test_tampered_state_is_refused_and_flow_survives(pg):
    state = _state_of(_start(pg))
    tampered = state[:-3] + ("xyz" if not state.endswith("xyz") else "abc")
    assert _err(_callback(pg, {"code": "c", "state": tampered})) == "state_invalid"
    assert _flows_count() == 1
    assert pg["google"].exchanges == []


def test_replayed_state_is_refused(pg):
    state = _state_of(_start(pg))
    assert _callback(pg, {"code": "c", "state": state}).headers["location"] == "/me/connections?connected=bigquery"
    assert _err(_callback(pg, {"code": "c2", "state": state})) == "flow_consumed"
    assert len(pg["google"].exchanges) == 1
    _assert_one_refusal(pg, "flow_consumed", "analyst1")


def test_state_of_another_user_does_not_complete_in_this_session(pg):
    state = _state_of(_start(pg))
    r = _callback(pg, {"code": "c", "state": state}, headers=_hdr(pg["admin_token"]))
    assert _err(r) == "session_mismatch"
    assert _flows_count() == 1
    assert pg["google"].exchanges == []
    assert _stored("admin1") is None and _stored("analyst1") is None
    _assert_one_refusal(pg, "session_mismatch", "admin1")
    assert not _actions(pg, "source_access.connect")


@pytest.mark.parametrize(
    "claims",
    [
        {"sub": "g2", "email": "someone-else@test.com", "email_verified": True},
        {"sub": "g2", "email": "analyst@test.com", "email_verified": False},
        {"sub": "g2", "email": None, "email_verified": False},
    ],
    ids=["other-email", "unverified", "no-email"],
)
def test_identity_mismatch_stores_nothing(pg, claims):
    pg["google"].claims = claims
    r = _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    assert _err(r) == "identity_mismatch"
    assert _stored() is None
    assert not _actions(pg, "source_access.connect")
    _assert_one_refusal(pg, "identity_mismatch", "analyst1")


def test_unverifiable_id_token_is_refused_and_audited(pg):
    from src.source_access.refusals import SourceAccessRefusal

    pg["google"].claims_error = SourceAccessRefusal("source_unavailable")
    assert _err(_callback(pg, {"code": "c", "state": _state_of(_start(pg))})) == "identity_unverified"
    assert _stored() is None
    assert not _actions(pg, "source_access.connect")
    _assert_one_refusal(pg, "identity_unverified", "analyst1")


def test_craftable_failures_are_not_audited(pg):
    state = _state_of(_start(pg))
    _callback(pg, {"code": "c", "state": state + "x"})
    _callback(pg, {"error": "access_denied", "state": state})
    assert not _actions(pg, "source_access.connect_refused")


def test_identity_mismatch_leaves_existing_credential_untouched(pg):
    assert _callback(pg, {"code": "c", "state": _state_of(_start(pg))}).status_code == 303
    before = _stored()
    pg["google"].claims = {"sub": "g2", "email": "intruder@test.com", "email_verified": True}
    assert _err(_callback(pg, {"code": "c", "state": _state_of(_start(pg))})) == "identity_mismatch"
    after = _stored()
    assert after["subject"] == before["subject"] and after["generation"] == before["generation"]


def test_upstream_error_is_mapped_never_echoed(pg):
    state = _state_of(_start(pg))
    r = _callback(pg, {"error": "access_denied", "error_description": "<script>alert(1)</script>", "state": state})
    assert _err(r) == "as_denied"
    assert "script" not in r.headers["location"]
    r = _callback(pg, {"error": "<b>weird</b>", "state": state})
    assert _err(r) == "as_error"


def test_missing_code_is_refused(pg):
    assert _err(_callback(pg, {"state": _state_of(_start(pg))})) == "missing_code_or_state"


def test_token_exchange_failure_lands_on_banner(pg):
    pg["google"].exchange_error = OAuthTokenError("token exchange failed (HTTP 400): invalid_grant")
    assert _err(_callback(pg, {"code": "c", "state": _state_of(_start(pg))})) == "token_exchange_failed"
    assert _stored() is None


def test_callback_unauthenticated_bounces_through_login(pg):
    r = pg["client"].get("/api/source-credentials/callback?code=c&state=s", follow_redirects=False)
    assert r.status_code == 303
    assert r.headers["location"].startswith("/login")


def test_status_reports_connection_without_secrets(pg):
    r = pg["client"].get("/api/source-credentials", headers=_analyst(pg))
    assert r.status_code == 200
    assert r.json() == [
        {
            "connection": "bigquery",
            "connected": False,
            "status": "not_connected",
            "display_key": None,
            "updated_at": None,
            "required": False,
        }
    ]
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    r = pg["client"].get("/api/source-credentials", headers=_analyst(pg))
    (item,) = r.json()
    assert item["connected"] is True and item["status"] == "active"
    assert item["display_key"] == "analyst@test.com"
    assert item["updated_at"]
    assert "at-secret-1" not in r.text and "rt-secret-1" not in r.text
    assert set(item) == {"connection", "connected", "status", "display_key", "updated_at", "required"}


def test_status_required_follows_enforcement_mode(pg, monkeypatch):

    set_bigquery_connection_mode("passthrough")
    (item,) = pg["client"].get("/api/source-credentials", headers=_analyst(pg)).json()
    assert item["required"] is True


def _modes_unresolvable(monkeypatch):
    from app.api import source_credentials as api
    from src.source_access.refusals import EnforcementUnresolvable

    def _unreadable():
        raise EnforcementUnresolvable("registry_unreadable")

    monkeypatch.setattr(api, "any_bigquery_passthrough", _unreadable)


def test_status_while_the_modes_are_unresolvable_still_answers(pg, monkeypatch):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    _modes_unresolvable(monkeypatch)
    r = pg["client"].get("/api/source-credentials", headers=_analyst(pg))
    assert r.status_code == 200, r.text
    (item,) = r.json()
    assert item["connected"] is True and item["required"] is False


def test_page_while_the_modes_are_unresolvable_still_renders_the_stored_card(pg, monkeypatch):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    _modes_unresolvable(monkeypatch)
    html = _page(pg)
    assert 'id="source-cred-bigquery"' in html
    assert "analyst@test.com" in html


def test_page_while_the_modes_are_unresolvable_without_a_credential(pg, monkeypatch):
    _modes_unresolvable(monkeypatch)
    assert 'id="source-cred-bigquery"' not in _page(pg)


def test_status_expired_credential_is_not_connected(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    from src.repositories import source_user_credentials_repo

    source_user_credentials_repo().mark_expired(CONN, "analyst1")
    (item,) = pg["client"].get("/api/source-credentials", headers=_analyst(pg)).json()
    assert item["connected"] is False and item["status"] == "expired"


def test_disconnect_revokes_and_deletes(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    r = pg["client"].delete(f"/api/source-credentials/{CONN}", headers=_analyst(pg))
    assert r.status_code == 204
    assert _stored() is None
    assert pg["google"].revoked == ["rt-secret-1"]
    disc = [a for a in pg["audits"] if a["action"] == "source_access.disconnect"]
    assert len(disc) == 1 and disc[0]["user_id"] == "analyst1"
    assert "secret" not in repr(disc[0])


def test_disconnect_deletes_even_when_revoke_fails(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    pg["google"].revoke_error = RuntimeError("google down")
    r = pg["client"].delete(f"/api/source-credentials/{CONN}", headers=_analyst(pg))
    assert r.status_code == 204
    assert _stored() is None


def test_reconnect_does_not_revoke_the_grant_it_just_stored(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    pg["google"].refresh_token = "rt-secret-2"
    assert _callback(pg, {"code": "c", "state": _state_of(_start(pg))}).status_code == 303
    assert _stored()["refresh_token"] == "rt-secret-2"
    assert pg["google"].revoked == []


def test_reconnect_with_same_refresh_token_does_not_revoke(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    assert pg["google"].revoked == []


def test_reconnect_succeeds_when_revoking_the_old_token_fails(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    pg["google"].refresh_token = "rt-secret-2"
    pg["google"].revoke_error = RuntimeError("google down")
    r = _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    assert r.headers["location"] == "/me/connections?connected=bigquery"
    assert _stored()["refresh_token"] == "rt-secret-2"


def test_disconnect_deletes_when_the_stored_credential_cannot_be_read(pg, monkeypatch):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    from app.api import source_credentials as api
    from app.secrets_vault import VaultKeyNotConfiguredError

    real = api.source_user_credentials_repo

    class Unreadable:
        def __init__(self, inner):
            self._inner = inner

        def get(self, *a, **kw):
            raise VaultKeyNotConfiguredError("no vault key")

        def __getattr__(self, name):
            return getattr(self._inner, name)

    monkeypatch.setattr(api, "source_user_credentials_repo", lambda: Unreadable(real()))
    r = pg["client"].delete(f"/api/source-credentials/{CONN}", headers=_analyst(pg))
    assert r.status_code == 204
    monkeypatch.setattr(api, "source_user_credentials_repo", real)
    assert _stored() is None
    assert pg["google"].revoked == []


def test_disconnect_when_not_connected_is_204_without_revoke(pg):
    r = pg["client"].delete(f"/api/source-credentials/{CONN}", headers=_analyst(pg))
    assert r.status_code == 204
    assert pg["google"].revoked == []


def test_disconnect_unknown_connection_is_404(pg):
    assert pg["client"].delete("/api/source-credentials/snowflake", headers=_analyst(pg)).status_code == 404


def test_disconnect_only_touches_own_row(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    r = pg["client"].delete(f"/api/source-credentials/{CONN}", headers=_hdr(pg["admin_token"]))
    assert r.status_code == 204
    assert _stored() is not None


def test_duckdb_backend_fails_with_typed_501(env, state_backend):
    if state_backend != "duckdb":
        pytest.skip("DuckDB-only assertion")
    c = env["client"]
    for resp in (
        c.get("/api/source-credentials", headers=_analyst(env)),
        c.delete(f"/api/source-credentials/{CONN}", headers=_analyst(env)),
        c.get(f"/api/source-credentials/{CONN}/connect", headers=_analyst(env), follow_redirects=False),
    ):
        assert resp.status_code == 501, resp.text
        assert resp.json()["error"] == "requires_postgres_backend"


def _page(e, query=""):
    r = e["client"].get(f"/_legacy/me/connections{query}", headers=_analyst(e))
    assert r.status_code == 200, r.text[:500]
    return r.text


def _page_api(e, query=""):
    r = e["client"].get(f"/api/me/connections{query}", headers=_analyst(e))
    assert r.status_code == 200, r.text[:500]
    return r.json()


def test_page_api_lists_the_required_card_when_passthrough_requires_it(pg):
    set_bigquery_connection_mode("passthrough")
    (card,) = _page_api(pg)["source_credentials"]
    assert card["connection"] == "bigquery"
    assert card["label"] == "Google (BigQuery)"
    assert card["required"] is True
    assert card["connected"] is False and card["stored"] is False


def test_page_api_hides_the_card_in_service_mode_without_a_credential(pg):
    assert _page_api(pg)["source_credentials"] == []


def test_page_api_shows_connected_card_and_banner(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    body = _page_api(pg, "?connected=bigquery")
    (card,) = body["source_credentials"]
    assert card["connected"] is True and card["stored"] is True
    assert card["display_key"] == "analyst@test.com"
    assert body["banner"]["connected_source"] == "bigquery"
    assert body["banner"]["connected_name"] == "Google (BigQuery)"
    assert "at-secret-1" not in str(body) and "rt-secret-1" not in str(body)


def test_page_api_connected_banner_needs_a_stored_credential(pg):
    assert _page_api(pg, "?connected=bigquery")["banner"]["connected_source"] == ""


def test_page_api_maps_error_code_to_fixed_message(pg):
    from app.api.source_credentials import SOURCE_CONNECT_ERROR_MESSAGES

    banner = _page_api(pg, "?connect_error=identity_mismatch")["banner"]
    assert banner["connect_error"] == SOURCE_CONNECT_ERROR_MESSAGES["identity_mismatch"]
    banner = _page_api(pg, "?connect_error=%3Cscript%3Ealert(1)%3C%2Fscript%3E")["banner"]
    assert "<script>" not in banner["connect_error"]


def test_page_api_reports_an_expired_card(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    from src.repositories import source_user_credentials_repo

    source_user_credentials_repo().mark_expired(CONN, "analyst1")
    (card,) = _page_api(pg)["source_credentials"]
    assert card["status"] == "expired"
    assert card["connected"] is False and card["stored"] is True


def test_page_shows_connect_card_when_passthrough_requires_it(pg, monkeypatch):

    set_bigquery_connection_mode("passthrough")
    html = _page(pg)
    assert 'id="source-cred-bigquery"' in html
    assert "Google (BigQuery)" in html
    assert 'href="/api/source-credentials/bigquery/connect"' in html
    assert "Not connected" in html


def test_page_hides_card_in_service_mode_without_a_credential(pg):
    assert 'id="source-cred-bigquery"' not in _page(pg)


def test_page_shows_connected_card_and_banner(pg):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    html = _page(pg, "?connected=bigquery")
    assert 'id="source-cred-bigquery"' in html
    assert "Connected <strong>Google (BigQuery)</strong>" in html
    assert "analyst@test.com" in html
    assert 'data-action="source-disconnect"' in html
    assert "at-secret-1" not in html and "rt-secret-1" not in html


def test_page_connected_banner_needs_a_stored_credential(pg):
    assert "Connected <strong>" not in _page(pg, "?connected=bigquery")


def test_page_maps_error_code_to_fixed_message(pg):
    html = _page(pg, "?connect_error=identity_mismatch")
    assert "connect the Google account that matches your sign-in" in html
    html = _page(pg, "?connect_error=%3Cscript%3Ealert(1)%3C%2Fscript%3E")
    assert "<script>alert(1)</script>" not in html


def test_page_on_duckdb_renders_without_the_card(env, state_backend, monkeypatch):
    if state_backend != "duckdb":
        pytest.skip("DuckDB-only assertion")

    set_bigquery_connection_mode("passthrough")
    assert 'id="source-cred-bigquery"' not in _page(env)
    assert _page_api(env)["source_credentials"] == []


_NON_PERSON_USERS = {
    "agent-pat": {"id": "analyst1", "email": "analyst@test.com", "kind": "human", "token_type": "agent_pat"},
    "data-app-pat": {
        "id": "analyst1",
        "email": "analyst@test.com",
        "kind": "human",
        "token_type": "pat",
        "pat_scope": "data-app:sales",
    },
    "keboola-header": {"id": "analyst1", "email": "analyst@test.com", "kind": "human", "token_type": "keboola_token"},
}


def _as_user(e, user):
    from app.auth.dependencies import get_current_user, get_optional_user

    app = e["client"].app
    app.dependency_overrides[get_current_user] = lambda: user
    app.dependency_overrides[get_optional_user] = lambda: user


def _view_as(monkeypatch):
    from app.auth import view_as

    ticket = view_as.ViewAsTicket(
        viewer_user_id="admin1",
        viewer_email="admin@test.com",
        target_user_id="analyst1",
        target_email="analyst@test.com",
    )
    monkeypatch.setattr(view_as, "active_ticket", lambda: ticket)


def _assert_all_refused(e):
    c = e["client"]
    r = c.get(f"/api/source-credentials/{CONN}/connect", follow_redirects=False)
    assert _err(r) == "principal_unresolvable"
    assert _flows_count() == 0
    r = c.get("/api/source-credentials/callback", params={"code": "c", "state": "s"}, follow_redirects=False)
    assert _err(r) == "principal_unresolvable"
    assert e["google"].exchanges == []
    r = c.delete(f"/api/source-credentials/{CONN}")
    assert r.status_code == 403
    assert e["google"].revoked == []
    r = c.get("/api/source-credentials")
    assert 400 <= r.status_code < 500
    assert r.json()["detail"]["reason"] == "principal_unresolvable"


@pytest.mark.parametrize("kind", sorted(_NON_PERSON_USERS))
def test_non_person_credentials_are_refused_everywhere(pg, kind):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    pg["google"].exchanges.clear()
    _as_user(pg, _NON_PERSON_USERS[kind])
    _assert_all_refused_after_connect(pg)


def test_view_as_is_refused_everywhere(pg, monkeypatch):
    _callback(pg, {"code": "c", "state": _state_of(_start(pg))})
    pg["google"].exchanges.clear()
    _as_user(pg, {"id": "analyst1", "email": "analyst@test.com", "kind": "human"})
    _view_as(monkeypatch)
    _assert_all_refused_after_connect(pg)


def _assert_all_refused_after_connect(e):
    from src.db_pg import get_engine

    with get_engine().begin() as c:
        c.execute(sa.text("DELETE FROM source_oauth_flows"))
    _assert_all_refused(e)
    assert _stored() is not None


def _start_with_next(e, next_path):
    set_bigquery_connection_mode("passthrough")
    r = e["client"].get(
        f"/api/source-credentials/{CONN}/connect",
        params={"next": next_path},
        headers=_analyst(e),
        follow_redirects=False,
    )
    assert r.status_code == 302, r.text
    return r.headers["location"]


def test_connect_after_sign_in_returns_to_the_original_target(pg):
    state = _state_of(_start_with_next(pg, "/catalog?q=1"))
    r = _callback(pg, {"code": "auth-code", "state": state})
    assert r.status_code == 303
    assert r.headers["location"] == "/catalog?q=1"
    assert _stored()["status"] == "active"


def test_declined_consent_after_sign_in_lands_on_the_target(pg):
    state = _state_of(_start_with_next(pg, "/catalog"))
    r = _callback(pg, {"error": "access_denied", "state": state})
    assert r.status_code == 303
    assert r.headers["location"] == "/catalog"
    assert _stored() is None


def test_a_refused_identity_after_sign_in_lands_on_the_target_and_is_audited(pg):
    pg["google"].claims = {"sub": "s", "email": "someone-else@test.com", "email_verified": True}
    state = _state_of(_start_with_next(pg, "/catalog"))
    r = _callback(pg, {"code": "auth-code", "state": state})
    assert r.headers["location"] == "/catalog"
    _assert_one_refusal(pg, "identity_mismatch", "analyst1")


def test_an_offsite_next_is_dropped(pg):
    state = _state_of(_start_with_next(pg, "https://evil.example/x"))
    r = _callback(pg, {"code": "auth-code", "state": state})
    assert r.headers["location"] == "/me/connections?connected=bigquery"


def test_connect_without_passthrough_after_sign_in_lands_on_the_target(pg):
    r = pg["client"].get(
        f"/api/source-credentials/{CONN}/connect",
        params={"next": "/catalog"},
        headers=_analyst(pg),
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/catalog"
    assert _flows_count() == 0


def test_an_unauthenticated_connect_keeps_its_target_through_login(pg):
    r = pg["client"].get(f"/api/source-credentials/{CONN}/connect", params={"next": "/catalog"}, follow_redirects=False)
    login_next = parse_qs(urlparse(r.headers["location"]).query)["next"][0]
    assert parse_qs(urlparse(login_next).query)["next"][0] == "/catalog"
