from __future__ import annotations

import time

import jwt as pyjwt
import pytest
from authlib.jose import JsonWebKey, JsonWebToken

from app.auth import mcp_edge_identity as edge
from src.db import get_system_db
from src.repositories.users import UserRepository

AUDIENCE = "edge-app-aud"
ISSUER = "https://team.example.cloudflareaccess.com"
JWKS_URL = "https://team.example.cloudflareaccess.com/cdn-cgi/access/certs"
KID = "edge-test-key"
MCP_MOUNT = "/api/mcp/http"

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-03-26",
        "capabilities": {},
        "clientInfo": {"name": "edge-test", "version": "0"},
    },
}


@pytest.fixture(scope="module")
def signing_key():
    return JsonWebKey.generate_key("RSA", 2048, is_private=True, options={"kid": KID})


def _sign(key, **overrides):
    now = int(time.time())
    claims = {
        "aud": [AUDIENCE],
        "iss": ISSUER,
        "email": "analyst@test.com",
        "sub": "edge-subject-1",
        "iat": now,
        "exp": now + 300,
    }
    claims.update({k: v for k, v in overrides.items() if v is not None})
    for k, v in overrides.items():
        if v is None:
            claims.pop(k, None)
    token = JsonWebToken(["RS256"]).encode({"alg": "RS256", "kid": KID}, claims, key)
    return token.decode() if isinstance(token, bytes) else token


@pytest.fixture
def edge_on(monkeypatch, signing_key):
    cfg = edge.EdgeIdentityConfig(
        header=edge.DEFAULT_HEADER,
        request_id_header=edge.DEFAULT_REQUEST_ID_HEADER,
        jwks_url=JWKS_URL,
        issuer=ISSUER,
        audience=AUDIENCE,
        allowed_email_domains=("test.com",),
        tool_allowlist=(),
    )
    jwks = {"keys": [signing_key.as_dict(is_private=False)]}
    monkeypatch.setattr(edge, "switched_on", lambda: True)
    monkeypatch.setattr(edge, "load", lambda: cfg)
    monkeypatch.setattr(edge, "_fetch_jwks", lambda url: jwks)
    edge._jwks_cache.clear()
    edge._token_cache.clear()
    edge._refusal_seen.clear()
    yield cfg
    edge._jwks_cache.clear()
    edge._token_cache.clear()
    edge._refusal_seen.clear()


@pytest.fixture(autouse=True)
def _restricted_profile(monkeypatch):
    monkeypatch.setattr(edge, "full_tools", lambda: False)


def _post(client, token=None, extra=None):
    headers = {"Accept": "application/json, text/event-stream"}
    if token is not None:
        headers[edge.DEFAULT_HEADER] = token
    headers.update(extra or {})
    return client.post(MCP_MOUNT, json=INIT, headers=headers, follow_redirects=True)


def _edge_rows():
    from src.repositories import oauth_clients_repo

    return oauth_clients_repo()


def _refusal_rows():
    import json

    conn = get_system_db()
    rows = conn.execute(
        "SELECT result, params FROM audit_log WHERE action = 'login_failed' AND user_id IS NULL ORDER BY result"
    ).fetchall()
    conn.close()
    return [(result, json.loads(params) if isinstance(params, str) else params) for result, params in rows]


def test_switch_off_header_is_ignored(seeded_app_fresh, monkeypatch, signing_key):
    monkeypatch.setattr(edge, "switched_on", lambda: False)
    with seeded_app_fresh["client"] as client:
        r = _post(client, _sign(signing_key))
    assert r.status_code == 401
    assert "invalid_edge_assertion" not in r.text


def test_other_audience_passes_through_untouched(seeded_app_fresh, edge_on, signing_key):
    with seeded_app_fresh["client"] as client:
        r = _post(client, _sign(signing_key, aud=["someone-else"]))
    assert r.status_code == 401
    assert "invalid_edge_assertion" not in r.text


def test_no_header_passes_through(seeded_app_fresh, edge_on):
    with seeded_app_fresh["client"] as client:
        r = _post(client)
    assert r.status_code == 401
    assert "invalid_edge_assertion" not in r.text


def _forged(alg, key):
    now = int(time.time())
    payload = {
        "aud": [AUDIENCE],
        "iss": ISSUER,
        "email": "analyst@test.com",
        "sub": "s",
        "iat": now,
        "exp": now + 300,
    }
    if alg == "none":
        return pyjwt.encode(payload, None, algorithm="none", headers={"kid": KID})
    return pyjwt.encode(payload, "x" * 40, algorithm=alg, headers={"kid": KID})


def test_invalid_assertions_are_401(seeded_app_fresh, edge_on, signing_key):
    other = JsonWebKey.generate_key("RSA", 2048, is_private=True, options={"kid": KID})
    now = int(time.time())
    bad = {
        "bad_signature": _sign(other),
        "expired": _sign(signing_key, iat=now - 1000, exp=now - 600),
        "wrong_issuer": _sign(signing_key, iss="https://evil.example"),
        "alg_none": _forged("none", None),
        "alg_hs256": _forged("HS256", None),
        "no_email": _sign(signing_key, email=None),
    }
    with seeded_app_fresh["client"] as client:
        for name, token in bad.items():
            r = _post(client, token)
            assert r.status_code == 401, name
            assert r.json() == {"error": "invalid_edge_assertion"}, name
    refusals = _refusal_rows()
    assert sorted(result for result, _ in refusals) == ["invalid_assertion", "issuer_mismatch", "missing_email"]
    assert all("edge_subject" not in params and params["provider"] == "mcp_edge_identity" for _, params in refusals)
    assert all("edge_email" not in params for _, params in refusals)


def test_unknown_inactive_and_foreign_domain_are_403(seeded_app_fresh, edge_on, signing_key):
    conn = get_system_db()
    repo = UserRepository(conn)
    repo.create(id="gone1", email="gone@test.com", name="Gone")
    conn.execute("UPDATE users SET active = FALSE WHERE id = 'gone1'")
    conn.close()
    with seeded_app_fresh["client"] as client:
        reported = {"nobody@test.com": "203.0.113.9", "gone@test.com": "203.0.113.9, 198.51.100.7"}
        for email in ("nobody@test.com", "gone@test.com", "analyst@other.example"):
            extra = {edge.DEFAULT_CLIENT_IP_HEADER: reported[email]} if email in reported else None
            r = _post(client, _sign(signing_key, email=email), extra=extra)
            assert r.status_code == 403, email
            assert r.json() == {"error": "no_active_account"}, email
    assert edge._token_cache == {}
    refusals = _refusal_rows()
    assert sorted(result for result, _ in refusals) == ["account_inactive", "email_domain_not_allowed", "no_account"]
    assert {params["edge_subject"] for _, params in refusals} == {"edge-subject-1"}
    assert {result: params["edge_email"] for result, params in refusals} == {
        "no_account": "nobody@test.com",
        "account_inactive": "gone@test.com",
        "email_domain_not_allowed": "analyst@other.example",
    }
    client_ips = {result: params.get("edge_client_ip") for result, params in refusals}
    assert client_ips == {"no_account": "203.0.113.9", "account_inactive": None, "email_domain_not_allowed": None}


def test_service_account_is_refused(edge_on, monkeypatch):
    class Repo:
        def get_by_email_ci(self, email):
            return {"id": "svc1", "email": email, "active": True, "kind": "service"}

    monkeypatch.setattr("src.repositories.users_repo", lambda: Repo())
    with pytest.raises(edge.NoActiveAccount, match="not_a_person"):
        edge.user_for_claims({"email": "svc@test.com"}, edge_on)


def test_valid_assertion_runs_as_user_and_ignores_incoming_bearer(seeded_app_fresh, edge_on, signing_key):
    captured = {}
    real = edge.mint_edge_token

    def spy(user):
        token = real(user)
        captured["token"] = token
        captured["user"] = user["id"]
        return token

    import app.api.mcp_streamable as streamable

    streamable.mint_edge_token = spy
    try:
        with seeded_app_fresh["client"] as client:
            r = _post(
                client,
                _sign(signing_key, email="Analyst@Test.com"),
                extra={"Authorization": "Bearer not-a-real-token", edge.DEFAULT_REQUEST_ID_HEADER: "ray-1"},
            )
    finally:
        streamable.mint_edge_token = real
    assert r.status_code == 200, r.text
    assert "serverInfo" in r.text
    assert captured["user"] == "analyst1"
    row = _edge_rows().get_access_token(captured["token"])
    assert row["client_id"] == edge.EDGE_CLIENT_ID
    assert row["subject"] == "analyst1"
    assert row["scopes"] == ["read"]
    assert int(time.time()) < row["expires_at"] <= int(time.time()) + edge.TOKEN_TTL_SECONDS


def test_minted_token_is_reused_until_near_expiry(seeded_app_fresh, edge_on):
    from concurrent.futures import ThreadPoolExecutor

    user = {"id": "analyst1", "email": "analyst@test.com"}
    with ThreadPoolExecutor(max_workers=8) as pool:
        concurrent = set(pool.map(lambda _: edge.mint_edge_token(user), range(8)))
    assert len(concurrent) == 1
    first = concurrent.pop()
    assert edge.mint_edge_token(user) == first
    edge._token_cache[("analyst1", True)] = (first, int(time.time()) + 10)
    assert edge.mint_edge_token(user) != first


def test_full_tools_token_leaves_admin_tools_to_the_role(seeded_app_fresh, edge_on, monkeypatch):
    from app.auth.pat_resolver import ADMIN_GATE_CLOSED_CLAIM

    user = {"id": "analyst1", "email": "analyst@test.com"}
    closed = edge.mint_edge_token(user)
    monkeypatch.setattr(edge, "full_tools", lambda: True)
    opened = edge.mint_edge_token(user)
    assert opened != closed
    assert pyjwt.decode(closed, options={"verify_signature": False})[ADMIN_GATE_CLOSED_CLAIM] is True
    assert ADMIN_GATE_CLOSED_CLAIM not in pyjwt.decode(opened, options={"verify_signature": False})


def _rpc(client, token, payload, request_id):
    headers = {
        "Accept": "application/json, text/event-stream",
        edge.DEFAULT_HEADER: token,
        edge.DEFAULT_REQUEST_ID_HEADER: request_id,
        edge.DEFAULT_CLIENT_IP_HEADER: "2001:db8::7",
    }
    r = client.post(MCP_MOUNT, json=payload, headers=headers, follow_redirects=True)
    assert r.status_code == 200, r.text
    if r.headers.get("content-type", "").startswith("text/event-stream"):
        data = [line[5:].strip() for line in r.text.splitlines() if line.startswith("data:")]
        import json

        return json.loads(data[-1])
    return r.json()


def test_edge_caller_sees_and_calls_only_allowlisted_read_only_tools(
    seeded_app_fresh, edge_on, signing_key, monkeypatch
):
    import dataclasses
    import json

    cfg = dataclasses.replace(edge_on, tool_allowlist=("catalog", "whoami", "artifact_share"))
    monkeypatch.setattr(edge, "load", lambda: cfg)
    token = _sign(signing_key)
    with seeded_app_fresh["client"] as client:
        listed = _rpc(client, token, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, "ray-list")
        names = {tool["name"] for tool in listed["result"]["tools"]}
        refused = _rpc(
            client,
            token,
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "artifact_share", "arguments": {"artifact_id": "a1"}},
            },
            "ray-refused",
        )
    assert names == {"catalog", "whoami"}
    assert refused["error"]["code"] == -32602
    assert "not available to this client" in refused["error"]["message"]
    conn = get_system_db()
    rows = conn.execute(
        "SELECT user_id, result, params FROM audit_log WHERE action = 'mcp.tool_call' AND resource = ?",
        ["mcp_tool:artifact_share"],
    ).fetchall()
    conn.close()
    assert len(rows) == 1
    user_id, result, params = rows[0]
    params = json.loads(params) if isinstance(params, str) else params
    assert (user_id, result) == ("analyst1", "error:tool_not_allowed")
    assert params["edge_subject"] == "edge-subject-1"
    assert params["edge_request_id"] == "ray-refused"
    assert params["edge_client_ip"] == "2001:db8::7"


def test_full_tools_with_empty_allowlist_serves_the_accounts_own_tools(
    seeded_app_fresh, edge_on, signing_key, monkeypatch
):
    from app.api.mcp.foundation_tools import ADMIN_TOOL_NAMES

    monkeypatch.setattr(edge, "full_tools", lambda: True)
    token = _sign(signing_key)
    with seeded_app_fresh["client"] as client:
        listed = _rpc(client, token, {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, "ray-list")
    tools = listed["result"]["tools"]
    assert any(not (tool.get("annotations") or {}).get("readOnlyHint") for tool in tools)
    assert not {tool["name"] for tool in tools} & ADMIN_TOOL_NAMES


def test_duplicate_assertion_header_is_401(seeded_app_fresh, edge_on, signing_key):
    token = _sign(signing_key)
    with seeded_app_fresh["client"] as client:
        r = client.post(
            MCP_MOUNT,
            json=INIT,
            headers=[
                ("Accept", "application/json, text/event-stream"),
                (edge.DEFAULT_HEADER, token),
                (edge.DEFAULT_HEADER, token),
            ],
            follow_redirects=True,
        )
    assert r.status_code == 401
    assert r.json() == {"error": "invalid_edge_assertion"}


def test_oversized_assertion_header_is_401(seeded_app_fresh, edge_on, signing_key):
    with seeded_app_fresh["client"] as client:
        r = _post(client, _sign(signing_key) + "a" * edge.MAX_ASSERTION_BYTES)
    assert r.status_code == 401
    assert r.json() == {"error": "invalid_edge_assertion"}


@pytest.mark.parametrize("name", ["jku", "x5u", "jwk", "x5c"])
def test_key_pointer_header_is_refused(seeded_app_fresh, edge_on, signing_key, name):
    now = int(time.time())
    claims = {"aud": [AUDIENCE], "iss": ISSUER, "email": "analyst@test.com", "sub": "s", "iat": now, "exp": now + 300}
    value = ["x"] if name == "x5c" else {"kty": "RSA"} if name == "jwk" else "https://evil.example/keys"
    raw = JsonWebToken(["RS256"]).encode({"alg": "RS256", "kid": KID, name: value}, claims, signing_key)
    token = raw.decode() if isinstance(raw, bytes) else raw
    with seeded_app_fresh["client"] as client:
        r = _post(client, token)
    assert r.status_code == 401
    assert r.json() == {"error": "invalid_edge_assertion"}


def _mock_jwks_client(monkeypatch, body, status=200):
    import httpx

    def build(**kwargs):
        return httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(status, content=body)))

    monkeypatch.setattr("src.net.ssrf_safe_client.build_client", build)


def test_oversized_jwks_fails_closed_when_nothing_cached(monkeypatch, signing_key):
    import json

    key = signing_key.as_dict(is_private=False)
    padding = "x" * (edge.JWKS_MAX_BYTES + 1)
    _mock_jwks_client(monkeypatch, json.dumps({"keys": [key], "pad": padding}).encode())
    edge._jwks_cache.clear()
    with pytest.raises(edge.EdgeAssertionError):
        edge._jwks_for(JWKS_URL, KID)


def test_jwks_keeps_only_rsa_keys_with_kid(monkeypatch, signing_key):
    import json

    good = signing_key.as_dict(is_private=False)
    body = json.dumps({"keys": [{"kty": "oct", "kid": "a", "k": "x"}, {"kty": "RSA", "n": "1", "e": "AQ"}, good]})
    _mock_jwks_client(monkeypatch, body.encode())
    assert [k["kid"] for k in edge._fetch_jwks(JWKS_URL)["keys"]] == [KID]
    _mock_jwks_client(monkeypatch, json.dumps({"keys": [{"kty": "oct", "kid": "a"}]}).encode())
    with pytest.raises(edge.EdgeAssertionError):
        edge._fetch_jwks(JWKS_URL)


def test_last_good_keys_expire_after_seven_days(monkeypatch, signing_key):
    jwks = {"keys": [signing_key.as_dict(is_private=False)]}
    clock = {"now": 1000.0}
    monkeypatch.setattr(edge, "_clock", lambda: clock["now"])
    monkeypatch.setattr(edge, "_fetch_jwks", lambda url: jwks)
    edge._jwks_cache.clear()
    assert edge._jwks_for(JWKS_URL, KID).doc == jwks

    def down(url):
        raise edge.EdgeAssertionError("jwks_unavailable")

    monkeypatch.setattr(edge, "_fetch_jwks", down)
    clock["now"] += edge.JWKS_MAX_AGE_SECONDS - 10
    assert edge._jwks_for(JWKS_URL, KID).doc == jwks
    clock["now"] += edge.JWKS_TTL_SECONDS
    with pytest.raises(edge.EdgeAssertionError):
        edge._jwks_for(JWKS_URL, KID)
    edge._jwks_cache.clear()


def test_key_outage_is_fetched_once_and_cached_keys_never_wait(monkeypatch, signing_key):
    import threading

    jwks = {"keys": [signing_key.as_dict(is_private=False)]}
    clock = {"now": 1000.0}
    calls = []

    def down(url):
        calls.append(url)
        raise edge.EdgeAssertionError("jwks_unavailable")

    monkeypatch.setattr(edge, "_clock", lambda: clock["now"])
    monkeypatch.setattr(edge, "_fetch_jwks", down)
    edge._jwks_cache.clear()
    for _ in range(3):
        with pytest.raises(edge.EdgeAssertionError, match="jwks_unavailable"):
            edge._jwks_for(JWKS_URL, KID)
    assert calls == [JWKS_URL]
    clock["now"] += edge.JWKS_MIN_REFETCH_SECONDS
    monkeypatch.setattr(edge, "_fetch_jwks", lambda url: jwks)
    assert edge._jwks_for(JWKS_URL, KID).doc == jwks
    clock["now"] += edge.JWKS_TTL_SECONDS
    served = {}
    reader = threading.Thread(target=lambda: served.setdefault("doc", edge._jwks_for(JWKS_URL, KID).doc))
    with edge._url_lock(JWKS_URL):
        reader.start()
        reader.join(timeout=5)
        assert served.get("doc") == jwks
    reader.join()
    edge._jwks_cache.clear()


def _save_edge(seeded_app, **section):
    return seeded_app["client"].post(
        "/api/admin/server-config",
        json={"sections": {"mcp_edge_identity": section}},
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
    )


GOOD_SECTION = {"jwks_url": JWKS_URL, "issuer": ISSUER, "audience": AUDIENCE}


@pytest.mark.parametrize(
    "override",
    [
        {"jwks_url": "https://203.0.113.5/certs"},
        {"jwks_url": "https://[2001:db8::1]/certs"},
        {"jwks_url": "http://team.example.cloudflareaccess.com/certs"},
        {"jwks_url": "https://user:pw@team.example.cloudflareaccess.com/certs"},
        {"jwks_url": "https://team.example.cloudflareaccess.com/certs?x=1"},
        {"issuer": "http://team.example.cloudflareaccess.com"},
        {"issuer": "https://team.example.cloudflareaccess.com/path"},
        {"audience": ""},
        {"audience": "bad aud\n"},
        {"header": "身份"},
        {"header": "Bad Header"},
        {"header": "Authorization"},
        {"request_id_header": "身份"},
        {"request_id_header": "cookie"},
        {"client_ip_header": "Cookie"},
        {"client_ip_header": "Bad Header"},
    ],
)
def test_config_save_refuses_unsafe_values(seeded_app, monkeypatch, override):
    monkeypatch.setattr(edge, "_fetch_jwks", lambda url: {"keys": [{"kid": KID}]})
    r = _save_edge(seeded_app, **{**GOOD_SECTION, **override})
    assert r.status_code == 422, r.text


def test_config_save_refuses_when_key_fetch_fails(seeded_app, monkeypatch):
    def down(url):
        raise edge.EdgeAssertionError("jwks_unavailable")

    monkeypatch.setattr(edge, "_fetch_jwks", down)
    r = _save_edge(seeded_app, **GOOD_SECTION)
    assert r.status_code == 422
    assert "jwks_unavailable" in r.text


def test_config_save_accepts_good_values(seeded_app, monkeypatch):
    fetched = []
    monkeypatch.setattr(edge, "_fetch_jwks", lambda url: fetched.append(url) or {"keys": [{"kid": KID}]})
    r = _save_edge(seeded_app, **GOOD_SECTION)
    assert r.status_code == 200, r.text
    assert fetched == [JWKS_URL]


def test_config_save_without_key_url_does_not_fetch(seeded_app, monkeypatch):
    def boom(url):
        raise AssertionError("fetched")

    monkeypatch.setattr(edge, "_fetch_jwks", boom)
    r = _save_edge(seeded_app, jwks_url="", audience="x")
    assert r.status_code == 200, r.text


def test_reported_client_ip_is_one_plain_ip_from_the_configured_header(seeded_app, monkeypatch):
    monkeypatch.setattr(edge, "_fetch_jwks", lambda url: {"keys": [{"kid": KID}]})
    assert _save_edge(seeded_app, client_ip_header="X-Edge-Client").status_code == 200
    cfg = edge.load()
    assert cfg.client_ip_header == "X-Edge-Client"

    def reported(*pairs):
        return edge.reported_client_ip([(k.encode(), v.encode()) for k, v in pairs], cfg)

    try:
        assert reported(("x-edge-client", "203.0.113.9"), ("cf-connecting-ip", "198.51.100.7")) == "203.0.113.9"
        assert reported(("cf-connecting-ip", "198.51.100.7")) == ""
        assert reported(("x-edge-client", "2001:DB8::7")) == "2001:db8::7"
        assert reported(("x-edge-client", "203.0.113.9"), ("x-edge-client", "198.51.100.7")) == ""
        assert reported(("x-edge-client", "fe80::1%" + "x" * 400)) == ""
    finally:
        _save_edge(seeded_app, client_ip_header=None)


def test_unusable_header_name_leaves_the_endpoint_untouched(seeded_app_fresh, monkeypatch, signing_key):
    from app import instance_config

    values = {
        ("mcp_edge_identity", "header"): "身份",
        ("mcp_edge_identity", "request_id_header"): "身份",
        ("mcp_edge_identity", "jwks_url"): JWKS_URL,
        ("mcp_edge_identity", "issuer"): ISSUER,
        ("mcp_edge_identity", "audience"): AUDIENCE,
        ("mcp_edge_identity", "allowed_email_domains"): ["test.com"],
    }
    real = instance_config.get_value
    monkeypatch.setattr(
        instance_config, "get_value", lambda *keys, default=None: values.get(keys, real(*keys, default=default))
    )
    monkeypatch.setattr(edge, "switched_on", lambda: True)
    cfg = edge.load()
    assert (cfg.header, cfg.request_id_header) == ("", "")
    assert edge.active_config() is None
    with seeded_app_fresh["client"] as client:
        r = _post(client, _sign(signing_key))
    assert r.status_code == 401
    assert "invalid_edge_assertion" not in r.text
