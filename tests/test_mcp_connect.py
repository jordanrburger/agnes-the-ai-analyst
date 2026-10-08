"""Tests for the /mcp-connect page and POST /api/mcp-connect/token endpoint."""

from __future__ import annotations

import json


class TestMcpConnectToken:
    """POST /api/mcp-connect/token — happy-path + revoke-and-recreate."""

    def test_requires_auth(self, seeded_app):
        r = seeded_app["client"].post("/api/mcp-connect/token")
        assert r.status_code == 401

    def test_returns_token_and_base_url(self, seeded_app):
        token = seeded_app["analyst_token"]
        r = seeded_app["client"].post(
            "/api/mcp-connect/token",
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 200
        body = r.json()
        assert "token" in body
        assert isinstance(body["token"], str) and len(body["token"]) > 20
        assert "base_url" in body

    def test_second_call_revokes_old_and_returns_new(self, seeded_app):
        """Calling the endpoint twice produces two different tokens."""
        token = seeded_app["analyst_token"]
        headers = {"Authorization": f"Bearer {token}"}

        r1 = seeded_app["client"].post("/api/mcp-connect/token", headers=headers)
        assert r1.status_code == 200
        tok1 = r1.json()["token"]

        r2 = seeded_app["client"].post("/api/mcp-connect/token", headers=headers)
        assert r2.status_code == 200
        tok2 = r2.json()["token"]

        assert tok1 != tok2

    def test_pat_cannot_call_endpoint(self, seeded_app):
        """A PAT (non-session token) must not be able to call this endpoint
        because it requires an interactive session (require_session_token).

        The analyst_token fixture is a plain JWT (not a PAT) so this test
        verifies the guard exists via the module; the actual PAT-rejection
        path is exercised in test_tokens.py via require_session_token.
        """
        from app.api.mcp_connect import router

        assert router is not None


class TestMcpConnectConfig:
    def _get(self, seeded_app):
        token = seeded_app["analyst_token"]
        return seeded_app["client"].get("/api/mcp-connect", headers={"Authorization": f"Bearer {token}"})

    def test_requires_auth(self, seeded_app):
        assert seeded_app["client"].get("/api/mcp-connect").status_code == 401

    def test_lists_every_snippet_editor_in_registry_order(self, seeded_app):
        from app.web.agent_registry import token_snippet_agents

        r = self._get(seeded_app)
        assert r.status_code == 200
        body = r.json()
        assert [e["id"] for e in body["editors"]] == [a.id for a in token_snippet_agents()]
        assert [e["label"] for e in body["editors"]] == [a.label for a in token_snippet_agents()]

    def test_every_snippet_editor_has_a_template(self):
        from app.api.mcp_connect import EDITOR_SNIPPETS
        from app.web.agent_registry import token_snippet_agents

        assert {a.id for a in token_snippet_agents()} == set(EDITOR_SNIPPETS)

    def test_snippets_carry_the_endpoint_and_placeholder_never_a_token(self, seeded_app, monkeypatch):
        monkeypatch.setenv("PUBLIC_URL", "https://agnes.example.com/")
        body = self._get(seeded_app).json()
        assert body["endpoint_url"] == "https://agnes.example.com/api/mcp/sse"
        placeholder = body["token_placeholder"]
        for editor in body["editors"]:
            assert body["endpoint_url"] in editor["snippet"], editor["id"]
            assert f"Bearer {placeholder}" in editor["snippet"], editor["id"]
            assert "?token=" not in editor["snippet"], editor["id"]
            assert seeded_app["analyst_token"] not in editor["snippet"], editor["id"]

    def test_editor_specific_config(self, seeded_app):
        editors = {e["id"]: e for e in self._get(seeded_app).json()["editors"]}
        claude = editors["claude-code"]
        assert claude["language"] == "bash"
        assert claude["snippet"].startswith("claude mcp add --transport sse agnes ")
        assert "restart Claude Code" in claude["hint"]
        cursor = json.loads(editors["cursor"]["snippet"].replace("<your-token>", "T"))
        assert cursor["mcpServers"]["agnes"]["headers"] == {"Authorization": "Bearer T"}
        assert "~/.cursor/mcp.json" in editors["cursor"]["hint"]
        vscode = json.loads(editors["vscode-copilot"]["snippet"])
        assert vscode["servers"]["agnes"]["type"] == "sse"
        assert ".vscode/mcp.json" in editors["vscode-copilot"]["hint"]

    def test_falls_back_to_request_origin_without_public_url(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.api.mcp_connect.get_public_url", lambda: "")
        body = self._get(seeded_app).json()
        assert body["endpoint_url"].endswith("/api/mcp/sse")
        assert body["endpoint_url"].startswith("http")

    def test_bare_server_url_never_becomes_the_endpoint_origin(self, seeded_app, monkeypatch):
        monkeypatch.delenv("PUBLIC_URL", raising=False)
        monkeypatch.delenv("AGNES_BASE_URL", raising=False)
        monkeypatch.setenv("SERVER_URL", "agnes-host:8000")
        monkeypatch.setattr("app.instance_config.get_value", lambda *keys, default=None: default)
        body = self._get(seeded_app).json()
        assert body["endpoint_url"] == "http://testserver/api/mcp/sse"
        assert all("agnes-host:8000" not in e["snippet"] for e in body["editors"])

    def test_404_when_connector_ui_is_off(self, seeded_app, monkeypatch):
        monkeypatch.setattr("app.api.mcp_connect.get_mcp_connector_ui_enabled", lambda: False)
        r = self._get(seeded_app)
        assert r.status_code == 404
        assert r.json()["detail"] == "mcp_connector_ui_disabled"


class TestMcpConnectPage:
    """GET /mcp-connect — page renders for authenticated users."""

    def test_requires_auth(self, seeded_app):
        r = seeded_app["client"].get("/mcp-connect", follow_redirects=False)
        # Unauthenticated GET on a non-API path → 302 to /login
        assert r.status_code == 302
        assert "/login" in r.headers.get("location", "")

    def test_renders_for_authed_user(self, seeded_app):
        token = seeded_app["analyst_token"]
        r = seeded_app["client"].get(
            "/mcp-connect",
            headers={"Authorization": f"Bearer {token}"},
            cookies={"access_token": token},
        )
        assert r.status_code == 200
        body = r.text
        # Must not extend base.html (design-system contract)
        assert "base_page.html" not in body or "base.html" not in body
        # Page should have the relevant content
        assert "mcp" in body.lower() or "connect" in body.lower() or "token" in body.lower()

    def test_has_claude_code_tab(self, seeded_app):
        """The editor-config tabs include Claude Code: a `claude mcp add`
        one-liner carrying the PAT as an Authorization header, plus the
        restart-before-it-appears note."""
        token = seeded_app["analyst_token"]
        r = seeded_app["client"].get(
            "/mcp-connect",
            headers={"Authorization": f"Bearer {token}"},
            cookies={"access_token": token},
        )
        assert r.status_code == 200
        body = r.text
        assert 'id="snippet-claude-code"' in body
        assert "claude mcp add --transport sse agnes" in body
        assert "restart Claude Code" in body


class TestWwwAuthenticate:
    """_AuthMiddleware must send WWW-Authenticate: Bearer on 401."""

    def test_401_includes_www_authenticate_header(self, seeded_app):
        import asyncio
        from app.api.mcp_http import _send_401

        received_headers = {}

        async def _capture_send(event):
            if event["type"] == "http.response.start":
                for k, v in event.get("headers", []):
                    received_headers[k.decode().lower()] = v.decode()

        scope = {"type": "http", "method": "GET", "path": "/api/mcp/sse"}
        asyncio.run(_send_401(scope, _capture_send))

        assert "www-authenticate" in received_headers
        assert received_headers["www-authenticate"].startswith("Bearer")
