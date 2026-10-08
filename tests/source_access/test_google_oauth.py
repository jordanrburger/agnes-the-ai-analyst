from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from authlib.jose import JsonWebKey, jwt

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


def _rsa_key(kid: str):
    return JsonWebKey.generate_key("RSA", 2048, {"kid": kid}, is_private=True)


@pytest.fixture(scope="module")
def signing_keys():
    return {"k1": _rsa_key("k1"), "k2": _rsa_key("k2"), "rogue": _rsa_key("k1")}


def _jwks(*keys) -> dict:
    return {"keys": [{**key.as_dict(is_private=False), "alg": "RS256", "use": "sig"} for key in keys]}


def _id_token(key, **overrides) -> str:
    now = int(time.time())
    payload = {
        "iss": "https://accounts.google.com",
        "aud": "cid.apps.example.com",
        "sub": "123",
        "email": "u@example.com",
        "email_verified": True,
        "iat": now,
        "exp": now + 3600,
        **overrides,
    }
    payload = {k: v for k, v in payload.items() if v is not None}
    return jwt.encode({"alg": "RS256", "kid": key.kid}, payload, key).decode()


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def jwks_source(monkeypatch, signing_keys):
    clock = _Clock()
    source = {"docs": [_jwks(signing_keys["k1"])], "fetches": 0, "clock": clock}

    def fetch():
        source["fetches"] += 1
        docs = source["docs"]
        return docs[min(source["fetches"], len(docs)) - 1]

    monkeypatch.setattr(google_oauth, "_fetch_google_jwks", fetch)
    monkeypatch.setattr(google_oauth, "_clock", clock)
    monkeypatch.setattr(google_oauth, "_jwks_state", {"doc": None, "fetched_at": 0.0})
    return source


def _claims(token: str) -> dict:
    return google_oauth.id_token_claims(TokenSet("at", "rt", 3600, None, id_token=token))


def _refusal(token: str) -> SourceAccessRefusal:
    with pytest.raises(SourceAccessRefusal) as exc:
        _claims(token)
    assert exc.value.reason == "source_unavailable"
    return exc.value


def test_id_token_claims_returns_verified_identity(google_env, jwks_source, signing_keys):
    assert _claims(_id_token(signing_keys["k1"])) == {"sub": "123", "email": "u@example.com", "email_verified": True}
    assert jwks_source["fetches"] == 1


def test_id_token_claims_accepts_bare_issuer(google_env, jwks_source, signing_keys):
    assert _claims(_id_token(signing_keys["k1"], iss="accounts.google.com"))["sub"] == "123"


def test_id_token_claims_unverified_email_is_reported_false(google_env, jwks_source, signing_keys):
    claims = _claims(_id_token(signing_keys["k1"], email_verified="true"))
    assert claims["email_verified"] is False


@pytest.mark.parametrize(
    "overrides",
    [
        {"aud": "someone-else.apps.example.com"},
        {"iss": "https://evil.example.com"},
        {"iss": None},
        {"exp": -10, "iat": -3700},
        {"exp": None},
        {"iat": 600},
    ],
    ids=["wrong-audience", "wrong-issuer", "no-issuer", "expired", "no-expiry", "issued-in-future"],
)
def test_id_token_claims_refuses_invalid_claims(google_env, jwks_source, signing_keys, overrides):
    now = int(time.time())
    claims = {
        key: now + value if key in ("exp", "iat") and value is not None else value for key, value in overrides.items()
    }
    refusal = _refusal(_id_token(signing_keys["k1"], **claims))
    assert refusal.hint == "Google's identity token could not be verified. Retry connecting."


def test_id_token_claims_refuses_bad_signature(google_env, jwks_source, signing_keys):
    refusal = _refusal(_id_token(signing_keys["rogue"]))
    assert refusal.hint == "Google's identity token could not be verified. Retry connecting."


def test_id_token_claims_refuses_tampered_payload(google_env, jwks_source, signing_keys):
    header, _, signature = _id_token(signing_keys["k1"]).split(".")
    _, forged, _ = _id_token(signing_keys["k1"], sub="999").split(".")
    _refusal(f"{header}.{forged}.{signature}")


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def test_id_token_claims_refuses_hmac_token_signed_with_public_key(google_env, jwks_source, signing_keys):
    public_pem = signing_keys["k1"].as_pem(is_private=False)
    now = int(time.time())
    header = _b64(json.dumps({"alg": "HS256", "kid": "k1"}).encode())
    payload = _b64(
        json.dumps(
            {
                "iss": "https://accounts.google.com",
                "aud": "cid.apps.example.com",
                "sub": "1",
                "iat": now,
                "exp": now + 60,
            }
        ).encode()
    )
    signature = _b64(hmac.new(public_pem, f"{header}.{payload}".encode(), hashlib.sha256).digest())
    _refusal(f"{header}.{payload}.{signature}")


def test_id_token_claims_refuses_garbage(google_env, jwks_source):
    _refusal("not-a-jwt")


def test_unknown_kid_refetches_once(google_env, jwks_source, signing_keys):
    jwks_source["docs"] = [_jwks(signing_keys["k1"]), _jwks(signing_keys["k1"], signing_keys["k2"])]
    _claims(_id_token(signing_keys["k1"]))
    jwks_source["clock"].now += google_oauth._JWKS_MIN_REFETCH_SEC
    assert _claims(_id_token(signing_keys["k2"]))["sub"] == "123"
    assert jwks_source["fetches"] == 2
    _claims(_id_token(signing_keys["k2"]))
    assert jwks_source["fetches"] == 2


def test_unknown_kid_is_refused_after_one_refetch(google_env, jwks_source, signing_keys):
    _claims(_id_token(signing_keys["k1"]))
    jwks_source["clock"].now += google_oauth._JWKS_MIN_REFETCH_SEC
    _refusal(_id_token(signing_keys["k2"]))
    assert jwks_source["fetches"] == 2


def test_unknown_kid_refetch_is_throttled(google_env, jwks_source, signing_keys):
    _claims(_id_token(signing_keys["k1"]))
    _refusal(_id_token(signing_keys["k2"]))
    _refusal(_id_token(signing_keys["k2"]))
    assert jwks_source["fetches"] == 1


def test_jwks_cache_expires(google_env, jwks_source, signing_keys):
    _claims(_id_token(signing_keys["k1"]))
    _claims(_id_token(signing_keys["k1"]))
    assert jwks_source["fetches"] == 1
    jwks_source["clock"].now += google_oauth._JWKS_TTL_SEC
    _claims(_id_token(signing_keys["k1"]))
    assert jwks_source["fetches"] == 2


def test_jwks_fetch_failure_without_cache_refuses(monkeypatch, google_env, jwks_source, signing_keys):
    def down():
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(google_oauth, "_fetch_google_jwks", down)
    _refusal(_id_token(signing_keys["k1"]))


def test_jwks_fetch_failure_keeps_cached_keys(monkeypatch, google_env, jwks_source, signing_keys):
    _claims(_id_token(signing_keys["k1"]))

    def down():
        raise httpx.ConnectTimeout("timed out")

    monkeypatch.setattr(google_oauth, "_fetch_google_jwks", down)
    jwks_source["clock"].now += google_oauth._JWKS_TTL_SEC
    assert _claims(_id_token(signing_keys["k1"]))["sub"] == "123"


def test_fetch_google_jwks_follows_openid_metadata(monkeypatch, signing_keys):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if str(request.url) == google_oauth.GOOGLE_OIDC_METADATA_URL:
            return httpx.Response(200, json={"jwks_uri": "https://www.googleapis.com/oauth2/v3/certs"})
        return httpx.Response(200, json=_jwks(signing_keys["k1"]))

    timeouts = []

    def client(*, timeout):
        timeouts.append(timeout)
        return httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout)

    monkeypatch.setattr(google_oauth, "build_oauth_http_client", client)
    doc = google_oauth._fetch_google_jwks()
    assert [key["kid"] for key in doc["keys"]] == ["k1"]
    assert seen == [google_oauth.GOOGLE_OIDC_METADATA_URL, "https://www.googleapis.com/oauth2/v3/certs"]
    assert timeouts == [google_oauth._JWKS_TIMEOUT_SEC]


@pytest.mark.parametrize(
    ("metadata", "jwks"),
    [
        ({"jwks_uri": "http://www.googleapis.com/oauth2/v3/certs"}, {"keys": [{"kid": "x"}]}),
        ({}, {"keys": [{"kid": "x"}]}),
        ({"jwks_uri": "https://www.googleapis.com/oauth2/v3/certs"}, {"keys": []}),
    ],
    ids=["plain-http-jwks-uri", "no-jwks-uri", "empty-key-set"],
)
def test_fetch_google_jwks_rejects_unusable_documents(monkeypatch, metadata, jwks):
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url) == google_oauth.GOOGLE_OIDC_METADATA_URL:
            return httpx.Response(200, json=metadata)
        return httpx.Response(200, json=jwks)

    monkeypatch.setattr(
        google_oauth,
        "build_oauth_http_client",
        lambda *, timeout: httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout),
    )
    with pytest.raises(ValueError):
        google_oauth._fetch_google_jwks()


@pytest.mark.parametrize(
    "jwks_uri",
    [
        "https://keys.example.com/oauth2/v3/certs",
        "https://www.googleapis.com.example.com/oauth2/v3/certs",
        "https://www.googleapis.com@keys.example.com/oauth2/v3/certs",
        "https://www.googleapis.com:8443/oauth2/v3/certs",
    ],
    ids=["foreign-host", "suffixed-host", "userinfo", "port"],
)
def test_fetch_google_jwks_never_contacts_a_jwks_uri_off_googles_host(monkeypatch, signing_keys, jwks_uri):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if str(request.url) == google_oauth.GOOGLE_OIDC_METADATA_URL:
            return httpx.Response(200, json={"jwks_uri": jwks_uri})
        return httpx.Response(200, json=_jwks(signing_keys["k1"]))

    monkeypatch.setattr(
        google_oauth,
        "build_oauth_http_client",
        lambda *, timeout: httpx.AsyncClient(transport=httpx.MockTransport(handler), timeout=timeout),
    )
    with pytest.raises(ValueError):
        google_oauth._fetch_google_jwks()
    assert seen == [google_oauth.GOOGLE_OIDC_METADATA_URL]


def test_id_token_claims_refuses_without_id_token(google_env):
    with pytest.raises(SourceAccessRefusal) as exc:
        google_oauth.id_token_claims(TokenSet("at", "rt", 3600, None))
    assert exc.value.reason == "source_unavailable"


def test_id_token_claims_refuses_without_subject(google_env, jwks_source, signing_keys):
    refusal = _refusal(_id_token(signing_keys["k1"], sub=None))
    assert refusal.hint == "Google's identity token names no account. Retry connecting."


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
