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
    yield cfg
    edge._jwks_cache.clear()
    edge._token_cache.clear()


def _post(client, token=None, extra=None):
    headers = {"Accept": "application/json, text/event-stream"}
    if token is not None:
        headers[edge.DEFAULT_HEADER] = token
    headers.update(extra or {})
    return client.post(MCP_MOUNT, json=INIT, headers=headers, follow_redirects=True)


def _edge_rows():
    from src.repositories import oauth_clients_repo

    return oauth_clients_repo()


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


def test_unknown_inactive_and_foreign_domain_are_403(seeded_app_fresh, edge_on, signing_key):
    conn = get_system_db()
    repo = UserRepository(conn)
    repo.create(id="gone1", email="gone@test.com", name="Gone")
    conn.execute("UPDATE users SET active = FALSE WHERE id = 'gone1'")
    conn.close()
    with seeded_app_fresh["client"] as client:
        for email in ("nobody@test.com", "gone@test.com", "analyst@other.example"):
            r = _post(client, _sign(signing_key, email=email))
            assert r.status_code == 403, email
            assert r.json() == {"error": "no_active_account"}, email
    assert edge._token_cache == {}


def test_service_account_is_refused(edge_on, monkeypatch):
    class Repo:
        def get_by_email_ci(self, email):
            return {"id": "svc1", "email": email, "active": True, "kind": "service"}

    monkeypatch.setattr("src.repositories.users_repo", lambda: Repo())
    assert edge.user_for_claims({"email": "svc@test.com"}, edge_on) is None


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
    user = {"id": "analyst1", "email": "analyst@test.com"}
    first = edge.mint_edge_token(user)
    assert edge.mint_edge_token(user) == first
    edge._token_cache["analyst1"] = (first, int(time.time()) + 10)
    assert edge.mint_edge_token(user) != first


def _rpc(client, token, payload, request_id):
    headers = {
        "Accept": "application/json, text/event-stream",
        edge.DEFAULT_HEADER: token,
        edge.DEFAULT_REQUEST_ID_HEADER: request_id,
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
    assert refused["result"]["isError"] is True
    assert "not available to this client" in json.dumps(refused["result"]["content"])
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
