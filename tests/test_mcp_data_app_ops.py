from __future__ import annotations

import asyncio
from unittest.mock import patch

import httpx
import pytest

pytest.importorskip("mcp", reason="mcp package not installed")

from mcp.server.mcpserver import MCPServer

from app.api.mcp.foundation_tools import register_foundation_tools
from cli.mcp import server
from cli.v2_client import V2ClientError

OPS_TOOLS = (
    "data_app_set_settings",
    "data_app_secrets_list",
    "data_app_secret_unset",
    "data_app_readiness",
    "data_app_stop",
    "data_app_delete",
)


@pytest.fixture
def harness():
    sent: list[httpx.Request] = []
    responses: list[httpx.Response] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return responses.pop(0) if responses else httpx.Response(200, json={})

    real_client = httpx.AsyncClient

    def _factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_client(*args, **kwargs)

    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=lambda: {"Authorization": "Bearer t"})
    tools = {name: mcp._tool_manager.get_tool(name).fn for name in OPS_TOOLS}
    with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=_factory):
        yield {"tools": tools, "sent": sent, "responses": responses}


def _run(coro):
    return asyncio.run(coro)


class TestFoundation:
    def test_set_settings_sends_only_given_fields(self, harness):
        harness["responses"].append(httpx.Response(200, json={"redeploy_required": True}))
        out = _run(
            harness["tools"]["data_app_set_settings"]("demo", env={"A": "1"}, unset_env=["B"], sleep_mode="pause")
        )
        assert out == {"redeploy_required": True}
        request = harness["sent"][0]
        assert request.method == "PATCH"
        assert request.url.path == "/api/data-apps/demo"
        import json

        assert json.loads(request.content) == {"sleep_mode": "pause", "env": {"A": "1"}, "unset_env": ["B"]}

    def test_set_settings_sends_the_size_class(self, harness):
        harness["responses"].append(httpx.Response(200, json={"size": "large"}))
        _run(harness["tools"]["data_app_set_settings"]("demo", size="large"))
        import json

        assert json.loads(harness["sent"][0].content) == {"size": "large"}

    def test_set_settings_for_a_non_admin_surfaces_the_403_text(self, harness):
        harness["responses"].append(httpx.Response(403, json={"detail": "admin_required_for_app_size"}))
        with pytest.raises(Exception, match="admin_required_for_app_size"):
            _run(harness["tools"]["data_app_set_settings"]("demo", size="large"))

    def test_set_settings_has_no_raw_limit_parameters(self, harness):
        import inspect

        params = inspect.signature(harness["tools"]["data_app_set_settings"]).parameters
        assert "size" in params
        assert "mem_limit" not in params
        assert "cpus" not in params

    def test_secrets_list(self, harness):
        harness["responses"].append(httpx.Response(200, json={"secrets": []}))
        assert _run(harness["tools"]["data_app_secrets_list"]("demo")) == {"secrets": []}
        assert harness["sent"][0].url.path == "/api/data-apps/demo/secrets"

    def test_secret_unset(self, harness):
        harness["responses"].append(
            httpx.Response(200, json={"name": "K", "removed": True, "redeploy_required": False})
        )
        out = _run(harness["tools"]["data_app_secret_unset"]("demo", "K"))
        assert out["removed"] is True
        assert harness["sent"][0].method == "DELETE"
        assert harness["sent"][0].url.path == "/api/data-apps/demo/secrets/K"

    def test_readiness_and_stop(self, harness):
        harness["responses"].append(httpx.Response(200, json={"state": "running", "ready": True}))
        assert _run(harness["tools"]["data_app_readiness"]("demo"))["ready"] is True
        harness["responses"].append(httpx.Response(200, json={"state": "stopped"}))
        assert _run(harness["tools"]["data_app_stop"]("demo")) == {"state": "stopped"}
        assert harness["sent"][1].method == "POST"
        assert harness["sent"][1].url.path == "/api/data-apps/demo/stop"

    def test_delete_requires_matching_confirm_slug(self, harness):
        with pytest.raises(ValueError, match="confirm_slug"):
            _run(harness["tools"]["data_app_delete"]("demo", "other"))
        assert harness["sent"] == []
        harness["responses"].append(httpx.Response(204))
        assert _run(harness["tools"]["data_app_delete"]("demo", "demo")) == {"status": "deleted"}
        assert harness["sent"][0].method == "DELETE"
        assert harness["sent"][0].url.path == "/api/data-apps/demo"

    def test_delete_docstring_says_irreversible(self, harness):
        assert "IRREVERSIBLE" in harness["tools"]["data_app_delete"].__doc__

    def test_no_tool_sets_a_secret(self):
        mcp = MCPServer("test")
        register_foundation_tools(mcp, base_url="http://internal", headers_fn=dict)
        names = {t.name for t in asyncio.run(mcp.list_tools())}
        assert not {n for n in names if "secret" in n and ("set" in n or "put" in n) and "unset" not in n}
        assert {"data_app_secrets_list", "data_app_secret_unset"} <= names


class TestStdio:
    def test_set_settings(self):
        with patch.object(server, "api_patch_json", return_value={"ok": 1}) as patched:
            server.data_app_set_settings("demo", idle_timeout_s=900, env={"A": "1"})
        patched.assert_called_once_with("/api/data-apps/demo", {"idle_timeout_s": 900, "env": {"A": "1"}})

    def test_set_settings_size(self):
        with patch.object(server, "api_patch_json", return_value={"ok": 1}) as patched:
            server.data_app_set_settings("demo", size="medium")
        patched.assert_called_once_with("/api/data-apps/demo", {"size": "medium"})

    def test_set_settings_has_no_raw_limit_parameters(self):
        import inspect

        params = inspect.signature(server.data_app_set_settings).parameters
        assert "size" in params
        assert "mem_limit" not in params
        assert "cpus" not in params

    def test_secrets_list_and_unset(self):
        with patch.object(server, "api_get_json", return_value={"secrets": []}) as get:
            server.data_app_secrets_list("demo")
        get.assert_called_once_with("/api/data-apps/demo/secrets")
        with patch.object(server, "api_delete", return_value={"removed": True}) as delete:
            server.data_app_secret_unset("demo", "K")
        delete.assert_called_once_with("/api/data-apps/demo/secrets/K")

    def test_readiness_stop(self):
        with patch.object(server, "api_get_json", return_value={}) as get:
            server.data_app_readiness("demo")
        get.assert_called_once_with("/api/data-apps/demo/readiness")
        with patch.object(server, "api_post_json", return_value={"state": "stopped"}) as post:
            server.data_app_stop("demo")
        post.assert_called_once_with("/api/data-apps/demo/stop", {})

    def test_delete_confirm(self):
        with patch.object(server, "api_delete") as delete, pytest.raises(ValueError, match="confirm_slug"):
            server.data_app_delete("demo", "")
        delete.assert_not_called()
        with patch.object(server, "api_delete", return_value={}) as delete:
            assert server.data_app_delete("demo", "demo") == {"status": "deleted"}
        delete.assert_called_once_with("/api/data-apps/demo")

    def test_server_refusal_surfaces(self):
        exc = V2ClientError(status_code=403, body={"detail": "forbidden"})
        with patch.object(server, "api_post_json", side_effect=exc), pytest.raises(ValueError, match="forbidden"):
            server.data_app_stop("demo")
