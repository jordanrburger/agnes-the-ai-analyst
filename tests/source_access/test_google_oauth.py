from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from app.auth.providers import google_data_oauth as google_oauth
from connectors.mcp.oauth_client import TokenSet, _token_set_from_response
from src.source_access.refusals import SourceAccessRefusal


@pytest.fixture
def google_env(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "cid.apps.example.com")
    monkeypatch.setenv("GOOGLE_CLIENT_SECRET", "csecret")


def test_constants_are_exact():
    assert google_oauth.GOOGLE_TOKEN_ENDPOINT == "https://oauth2.googleapis.com/token"
    assert google_oauth.GOOGLE_AUTH_ENDPOINT == "https://accounts.google.com/o/oauth2/v2/auth"
    assert google_oauth.DATA_SCOPES == (
        "openid",
        "email",
        "https://www.googleapis.com/auth/cloud-platform.read-only",
    )


def test_client_credentials_read_at_call_time(monkeypatch, google_env):
    assert google_oauth.google_client_credentials() == ("cid.apps.example.com", "csecret")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "other")
    assert google_oauth.google_client_credentials()[0] == "other"


@pytest.mark.parametrize("unset", ["GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET"])
def test_missing_client_credentials_refuse_source_unavailable(monkeypatch, google_env, unset):
    monkeypatch.delenv(unset)
    with pytest.raises(SourceAccessRefusal) as exc:
        google_oauth.google_client_credentials()
    assert exc.value.reason == "source_unavailable"
    assert exc.value.status_code == 502
    assert "not configured" in exc.value.hint


def test_consent_url_carries_offline_incremental_consent(google_env):
    url = google_oauth.consent_url(
        state="st", redirect_uri="https://agnes.example.com/cb", code_challenge="chal", login_hint="u@example.com"
    )
    parsed = urlparse(url)
    assert f"{parsed.scheme}://{parsed.netloc}{parsed.path}" == google_oauth.GOOGLE_AUTH_ENDPOINT
    q = {k: v[0] for k, v in parse_qs(parsed.query).items()}
    assert q == {
        "response_type": "code",
        "client_id": "cid.apps.example.com",
        "redirect_uri": "https://agnes.example.com/cb",
        "scope": "openid email https://www.googleapis.com/auth/cloud-platform.read-only",
        "access_type": "offline",
        "include_granted_scopes": "true",
        "prompt": "consent",
        "state": "st",
        "code_challenge": "chal",
        "code_challenge_method": "S256",
        "login_hint": "u@example.com",
    }
    assert "bigquery.readonly" not in url


def test_consent_url_omits_absent_login_hint(google_env):
    url = google_oauth.consent_url(state="st", redirect_uri="https://x/cb", code_challenge="c", login_hint=None)
    assert "login_hint" not in parse_qs(urlparse(url).query)


def test_token_response_keeps_id_token():
    ts = _token_set_from_response({"access_token": "at", "id_token": "jwt", "expires_in": 3599})
    assert ts.id_token == "jwt"
    assert TokenSet("at", None, None, None).id_token is None


def test_id_token_claims_verifies_against_client_id(monkeypatch, google_env):
    seen = {}

    def fake_verify(token, request, audience=None):
        seen["token"], seen["audience"] = token, audience
        return {"sub": "123", "email": "u@example.com", "email_verified": True, "iss": "https://accounts.google.com"}

    monkeypatch.setattr("google.oauth2.id_token.verify_oauth2_token", fake_verify)
    claims = google_oauth.id_token_claims(TokenSet("at", "rt", 3600, None, id_token="jwt"))
    assert claims == {"sub": "123", "email": "u@example.com", "email_verified": True}
    assert seen == {"token": "jwt", "audience": "cid.apps.example.com"}


def test_id_token_claims_refuses_without_id_token(google_env):
    with pytest.raises(SourceAccessRefusal) as exc:
        google_oauth.id_token_claims(TokenSet("at", "rt", 3600, None))
    assert exc.value.reason == "source_unavailable"


def test_id_token_claims_refuses_on_verification_failure(monkeypatch, google_env):
    def boom(*a, **k):
        raise ValueError("Token has wrong audience")

    monkeypatch.setattr("google.oauth2.id_token.verify_oauth2_token", boom)
    with pytest.raises(SourceAccessRefusal) as exc:
        google_oauth.id_token_claims(TokenSet("at", "rt", 3600, None, id_token="jwt"))
    assert exc.value.reason == "source_unavailable"


def test_id_token_claims_refuses_without_subject(monkeypatch, google_env):
    monkeypatch.setattr("google.oauth2.id_token.verify_oauth2_token", lambda *a, **k: {"email": "u@example.com"})
    with pytest.raises(SourceAccessRefusal):
        google_oauth.id_token_claims(TokenSet("at", "rt", 3600, None, id_token="jwt"))


def test_refresh_posts_to_google_with_env_client(monkeypatch, google_env):
    calls = {}

    async def fake_refresh(**kwargs):
        calls.update(kwargs)
        return TokenSet("new", None, 3599, None)

    monkeypatch.setattr(google_oauth, "refresh_access_token", fake_refresh)
    ts = google_oauth.refresh("rt-1")
    assert ts.access_token == "new"
    assert calls["token_endpoint"] == google_oauth.GOOGLE_TOKEN_ENDPOINT
    assert calls["client_id"] == "cid.apps.example.com"
    assert calls["client_secret"] == "csecret"
    assert calls["refresh_token"] == "rt-1"


def test_refresh_works_when_called_from_a_running_event_loop(monkeypatch, google_env):
    import asyncio

    async def fake_refresh(**kwargs):
        return TokenSet("new", None, 3599, None)

    monkeypatch.setattr(google_oauth, "refresh_access_token", fake_refresh)

    async def caller():
        return google_oauth.refresh("rt-1")

    assert asyncio.run(caller()).access_token == "new"


def test_exchange_code_passes_pkce_verifier(monkeypatch, google_env):
    calls = {}

    async def fake_exchange(**kwargs):
        calls.update(kwargs)
        return TokenSet("at", "rt", 3599, "openid", id_token="jwt")

    monkeypatch.setattr(google_oauth, "exchange_code_for_token", fake_exchange)
    ts = google_oauth.exchange_code(code="c", redirect_uri="https://x/cb", code_verifier="v")
    assert ts.id_token == "jwt"
    assert calls["code_verifier"] == "v"
    assert calls["token_endpoint"] == google_oauth.GOOGLE_TOKEN_ENDPOINT


class _FakeRevokeClient:
    def __init__(self, calls, status=200):
        self.calls = calls
        self.status = status

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, data=None, headers=None):
        import httpx

        self.calls.append({"url": url, "data": data})
        return httpx.Response(self.status, request=httpx.Request("POST", url))


def test_revoke_posts_token_in_body_to_constant_endpoint(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(google_oauth, "build_oauth_http_client", lambda **_: _FakeRevokeClient(calls))
    assert google_oauth.revoke("rt-secret") is True
    assert calls == [{"url": "https://oauth2.googleapis.com/revoke", "data": {"token": "rt-secret"}}]
    assert google_oauth.GOOGLE_REVOKE_ENDPOINT == "https://oauth2.googleapis.com/revoke"


def test_revoke_reports_failure_without_raising(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(google_oauth, "build_oauth_http_client", lambda **_: _FakeRevokeClient(calls, status=400))
    assert google_oauth.revoke("rt-secret") is False

    def boom(**_):
        raise RuntimeError("unreachable")

    monkeypatch.setattr(google_oauth, "build_oauth_http_client", boom)
    assert google_oauth.revoke("rt-secret") is False
