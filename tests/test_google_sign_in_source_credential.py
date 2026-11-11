from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlparse

import pytest
from authlib.integrations.starlette_client import OAuth
from fastapi.testclient import TestClient

from tests.helpers.bigquery_mode import set_bigquery_connection_mode

DATA_SCOPE = "https://www.googleapis.com/auth/cloud-platform.read-only"
EMAIL = "tester@example.com"


class FakeCredentials:
    def __init__(self):
        self.rows: dict[tuple[str, str], dict] = {}
        self.upsert_error: Exception | None = None

    def upsert(self, connection_key, user_id, **kw):
        if self.upsert_error:
            raise self.upsert_error
        self.rows[(connection_key, user_id)] = {"status": "active", **kw}

    def get(self, connection_key, user_id):
        return self.rows.get((connection_key, user_id))


class _Mode:
    def __setitem__(self, key, value):
        set_bigquery_connection_mode("passthrough" if value else "service")


@pytest.fixture
def env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-32chars-minimum!!!!!")

    import app.api.source_credentials as api
    import app.auth.group_sync as gs_mod
    import app.auth.providers.google as g_mod

    mode = _Mode()
    mode["passthrough"] = True
    monkeypatch.setattr(g_mod, "is_available", lambda: True)
    monkeypatch.setattr(gs_mod, "fetch_user_groups", lambda email: [])
    creds = FakeCredentials()
    monkeypatch.setattr(api, "source_user_credentials_repo", lambda: creds)
    audits: list[dict] = []
    monkeypatch.setattr(api, "log_safe", lambda **kw: audits.append(kw))

    token = {
        "access_token": "at-secret",
        "refresh_token": "rt-secret",
        "expires_in": 3599,
        "scope": f"openid {DATA_SCOPE} https://www.googleapis.com/auth/userinfo.email",
        "userinfo": {"sub": "google-sub-1", "email": EMAIL, "email_verified": True, "name": "Tester"},
    }
    fake = SimpleNamespace(authorize_access_token=AsyncMock(side_effect=lambda request: dict(token)))
    monkeypatch.setattr(g_mod.oauth, "google", fake, raising=False)
    return {
        "client": TestClient(shared_app, follow_redirects=False),
        "mode": mode,
        "token": token,
        "creds": creds,
        "audits": audits,
        "g_mod": g_mod,
    }


def _callback(env):
    resp = env["client"].get("/auth/google/callback?code=x&state=y")
    assert resp.status_code == 302, resp.text
    assert "error=" not in resp.headers["location"]
    assert "access_token" in resp.cookies
    return resp


def _stored(env):
    return [v for (conn, _), v in env["creds"].rows.items() if conn == "bigquery"]


def _actions(env, action):
    return [a for a in env["audits"] if a["action"] == action]


def test_passthrough_sign_in_stores_the_source_credential(env):
    _callback(env)
    rows = _stored(env)
    assert len(rows) == 1
    row = rows[0]
    assert row["access_token"] == "at-secret"
    assert row["refresh_token"] == "rt-secret"
    assert row["subject"] == "google-sub-1"
    assert row["display_key"] == EMAIL
    assert DATA_SCOPE in row["scopes"].split()
    assert row["expires_at"] is not None
    connects = _actions(env, "source_access.connect")
    assert len(connects) == 1
    assert connects[0]["params"]["source"] == "google_sign_in"
    assert connects[0]["params"]["offline_access"] is True
    assert "secret" not in repr(connects[0])


def test_email_match_is_case_insensitive(env):
    env["token"]["userinfo"]["email"] = EMAIL.upper()
    _callback(env)
    assert len(_stored(env)) == 1


def test_unchecked_data_scope_logs_in_without_a_credential(env):
    env["token"]["scope"] = "openid https://www.googleapis.com/auth/userinfo.email"
    _callback(env)
    assert _stored(env) == []
    assert not _actions(env, "source_access.connect")
    [refused] = _actions(env, "source_access.connect_refused")
    assert refused["params"] == {"connection": "bigquery", "reason": "scope_not_granted"}


def test_an_unresolvable_mode_asks_for_the_sign_in_scopes_only(real_oauth, monkeypatch):
    from src.source_access import modes
    from src.source_access.refusals import EnforcementUnresolvable

    def _unreadable():
        raise EnforcementUnresolvable("registry_unreadable")

    monkeypatch.setattr(modes, "any_bigquery_passthrough", _unreadable)
    params = _login_params(real_oauth)
    assert params["scope"].split() == ["openid", "email", "profile"]
    assert "access_type" not in params


def test_missing_refresh_token_is_never_stored(env):
    del env["token"]["refresh_token"]
    _callback(env)
    assert _stored(env) == []
    assert not _actions(env, "source_access.connect_refused")


@pytest.mark.parametrize(
    "userinfo",
    [
        {"sub": "google-sub-1", "email": "someone-else@example.com", "email_verified": True},
    ],
)
def test_identity_mismatch_refuses_the_credential_but_not_the_login(env, monkeypatch, userinfo):
    import app.auth.providers.google as g_mod

    def resolve(request):
        return {**env["token"], "userinfo": {**userinfo, "name": "Tester"}}

    monkeypatch.setattr(
        g_mod.oauth,
        "google",
        SimpleNamespace(authorize_access_token=AsyncMock(side_effect=resolve)),
        raising=False,
    )
    import app.auth.provisioning as prov

    real = prov.ensure_user
    monkeypatch.setattr(prov, "ensure_user", lambda email, name, **kw: real(EMAIL, name, **kw))
    _callback(env)
    assert _stored(env) == []
    refusals = _actions(env, "source_access.connect_refused")
    assert len(refusals) == 1
    assert refusals[0]["params"] == {"connection": "bigquery", "reason": "identity_mismatch"}


def test_storage_failure_never_breaks_login(env):
    env["creds"].upsert_error = RuntimeError("vault down at-secret")
    _callback(env)
    assert _stored(env) == []


def test_service_mode_never_stores(env):
    env["mode"]["passthrough"] = False
    _callback(env)
    assert _stored(env) == []
    assert not env["audits"]


@pytest.fixture
def real_oauth(env, monkeypatch):
    g_mod = env["g_mod"]
    oauth = OAuth()
    oauth.register(
        name="google",
        client_id="cid.apps.googleusercontent.com",
        client_secret="csecret",
        authorize_url="https://accounts.google.com/o/oauth2/v2/auth",
        access_token_url="https://oauth2.googleapis.com/token",
        client_kwargs=dict(g_mod.CLIENT_KWARGS),
    )
    monkeypatch.setattr(g_mod, "oauth", oauth)
    return env


def _login_params(env, **kw):
    resp = env["client"].get("/auth/google/login", **kw)
    assert resp.status_code == 302, resp.text
    loc = urlparse(resp.headers["location"])
    assert loc.netloc == "accounts.google.com"
    return {k: v[0] for k, v in parse_qs(loc.query).items()}


def test_service_mode_login_asks_only_for_sign_in(real_oauth):
    real_oauth["mode"]["passthrough"] = False
    params = _login_params(real_oauth)
    assert params["scope"].split() == ["openid", "email", "profile"]
    assert "access_type" not in params
    assert "prompt" not in params
    assert "include_granted_scopes" not in params
    assert params["code_challenge_method"] == "S256"


def test_passthrough_login_asks_for_the_data_scope_offline_without_forcing_consent(real_oauth):
    params = _login_params(real_oauth)
    assert set(params["scope"].split()) == {"openid", "email", "profile", DATA_SCOPE}
    assert params["access_type"] == "offline"
    assert "include_granted_scopes" not in params
    assert "prompt" not in params
    assert params["code_challenge_method"] == "S256"
    assert params["code_challenge"]


def test_no_refresh_token_leaves_an_existing_credential_untouched(env):
    existing = {"status": "active", "access_token": "old-at", "refresh_token": "old-rt", "subject": "google-sub-1"}
    resp = env["client"].get("/auth/google/callback?code=x&state=y")
    assert resp.status_code == 302
    user_ids = [uid for (conn, uid) in env["creds"].rows if conn == "bigquery"]
    assert len(user_ids) == 1
    env["creds"].rows[("bigquery", user_ids[0])] = dict(existing)
    env["audits"].clear()
    del env["token"]["refresh_token"]
    _callback(env)
    assert env["creds"].rows[("bigquery", user_ids[0])] == existing
    assert not _actions(env, "source_access.connect")
    assert not _actions(env, "source_access.connect_refused")


def _gated_callback(env):
    resp = env["client"].get("/auth/google/callback?code=x&state=y")
    assert resp.status_code in (302, 307)
    assert "access_token" not in resp.cookies
    assert _stored(env) == []
    assert not env["audits"]
    return resp.headers["location"]


def test_deactivated_sign_in_stores_nothing(env, monkeypatch):
    import app.auth.provisioning as prov

    def deactivated(email, name, **kw):
        raise prov.UserDeactivatedError(email)

    monkeypatch.setattr(prov, "ensure_user", deactivated)
    assert _gated_callback(env) == "/login?error=deactivated"


def test_domain_refused_sign_in_stores_nothing(env, monkeypatch):
    monkeypatch.setattr(env["g_mod"], "get_allowed_domains", lambda: ["other.example"])
    assert _gated_callback(env) == "/login?error=domain_not_allowed"


def test_group_denied_sign_in_stores_nothing(env, monkeypatch):
    import app.auth.group_sync as gs_mod

    monkeypatch.setenv("AGNES_GOOGLE_GROUP_PREFIX", "grp_acme_")
    monkeypatch.setattr(gs_mod, "fetch_user_groups", lambda email: ["drinks@example.com"])
    assert _gated_callback(env) == "/login?error=not_in_allowed_group"


@pytest.mark.parametrize("verified", [{"email_verified": False}, {}])
def test_unverified_email_sign_in_stores_nothing(env, monkeypatch, verified):
    import app.auth.providers.google as g_mod

    userinfo = {"sub": "google-sub-1", "email": EMAIL, "name": "Tester", **verified}
    monkeypatch.setattr(
        g_mod.oauth,
        "google",
        SimpleNamespace(authorize_access_token=AsyncMock(return_value={**env["token"], "userinfo": userinfo})),
        raising=False,
    )
    assert _gated_callback(env) == "/login?error=google_email_unverified"


def test_pkce_code_verifier_reaches_the_token_exchange(real_oauth, monkeypatch):
    import base64
    import hashlib

    params = _login_params(real_oauth)
    sent: dict = {}

    async def fetch_access_token(**kw):
        sent.update(kw)
        return {"access_token": "at", "token_type": "Bearer"}

    monkeypatch.setattr(real_oauth["g_mod"].oauth.google, "fetch_access_token", fetch_access_token)
    resp = real_oauth["client"].get(f"/auth/google/callback?code=c1&state={params['state']}")
    assert resp.status_code in (302, 307)
    verifier = sent["code_verifier"]
    digest = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert digest == params["code_challenge"]
    assert sent["code"] == "c1"


@pytest.mark.parametrize("error", ["access_denied", "admin_policy_enforced"])
def test_refused_data_scope_retries_sign_in_once_without_it(real_oauth, error):
    client = real_oauth["client"]
    first = _login_params(real_oauth, params={"next": "/chat"})
    assert DATA_SCOPE in first["scope"].split()

    resp = client.get(f"/auth/google/callback?error={error}&state={first['state']}")
    assert resp.status_code in (302, 307)
    assert urlparse(resp.headers["location"]).path == "/auth/google/login"

    retry = urlparse(client.get(resp.headers["location"]).headers["location"])
    retry_params = {k: v[0] for k, v in parse_qs(retry.query).items()}
    assert retry.netloc == "accounts.google.com"
    assert retry_params["scope"].split() == ["openid", "email", "profile"]
    assert "access_type" not in retry_params
    assert "include_granted_scopes" not in retry_params

    again = client.get(f"/auth/google/callback?error={error}&state={retry_params['state']}")
    assert again.status_code in (302, 307)
    assert again.headers["location"] == "/login?error=oauth_failed&next=%2Fchat"

    fresh = _login_params(real_oauth)
    assert DATA_SCOPE in fresh["scope"].split()


def test_retry_keeps_the_post_login_target(real_oauth, monkeypatch):
    client = real_oauth["client"]
    first = _login_params(real_oauth, params={"next": "/chat"})
    resp = client.get(f"/auth/google/callback?error=access_denied&state={first['state']}")
    retry = urlparse(client.get(resp.headers["location"]).headers["location"])
    state = parse_qs(retry.query)["state"][0]

    async def fetch_access_token(**kw):
        return {"access_token": "at", "token_type": "Bearer"}

    monkeypatch.setattr(real_oauth["g_mod"].oauth.google, "fetch_access_token", fetch_access_token)
    monkeypatch.setattr(
        real_oauth["g_mod"].oauth.google,
        "authorize_access_token",
        AsyncMock(return_value={"userinfo": {"email": EMAIL, "email_verified": True, "name": "T", "sub": "s"}}),
    )
    done = client.get(f"/auth/google/callback?code=c&state={state}")
    assert done.status_code == 302
    assert done.headers["location"] == "/chat"


def test_service_mode_refusal_does_not_retry(real_oauth):
    real_oauth["mode"]["passthrough"] = False
    first = _login_params(real_oauth)
    resp = real_oauth["client"].get(f"/auth/google/callback?error=access_denied&state={first['state']}")
    assert resp.headers["location"] == "/login?error=oauth_failed"
