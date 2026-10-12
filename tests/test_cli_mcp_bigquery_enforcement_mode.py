from __future__ import annotations

import asyncio
from unittest.mock import MagicMock, patch

import httpx
import pytest
from mcp.server.mcpserver import MCPServer

from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


def test_connection_mode_sends_only_the_mode():
    with (
        patch("cli.commands.admin_connection.api_get") as get,
        patch(
            "cli.commands.admin_connection.api_put",
            return_value=_resp(200, {"id": "C1", "enforcement_mode": "passthrough"}),
        ) as put,
    ):
        result = runner.invoke(app, ["admin", "connection", "mode", "C1", "passthrough"])
    assert result.exit_code == 0, result.output
    get.assert_not_called()
    assert put.call_args.args[0] == "/api/admin/source-connections/C1"
    assert put.call_args.kwargs["json"] == {"enforcement_mode": "passthrough"}
    assert "passthrough" in result.output


def test_connection_remove_sends_no_confirmation_by_default():
    with patch("cli.commands.admin_connection.api_delete", return_value=_resp(204)) as delete:
        result = runner.invoke(app, ["admin", "connection", "remove", "C1", "--yes"])
    assert result.exit_code == 0, result.output
    assert not delete.call_args.kwargs.get("params")


def test_mcp_register_tool_forwards_the_mode(seeded_app):
    from app.api.mcp.foundation_tools import register_foundation_tools

    sent: list[httpx.Request] = []
    real_client = httpx.AsyncClient

    def _handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(201, json={"id": "orders"})

    def _client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(_handler)
        return real_client(*args, **kwargs)

    mcp = MCPServer("test")
    register_foundation_tools(mcp, base_url="http://internal", headers_fn=dict)
    tool = mcp._tool_manager.get_tool("admin_register_table").fn
    with patch("app.api.mcp.foundation_tools.httpx.AsyncClient", side_effect=_client_factory):
        asyncio.run(tool(name="orders", source_type="bigquery", bucket="fin", enforcement_mode="passthrough"))
        asyncio.run(tool(name="orders2", source_type="bigquery", bucket="fin"))
    import json

    assert json.loads(sent[0].content)["enforcement_mode"] == "passthrough"
    assert "enforcement_mode" not in json.loads(sent[1].content)


def test_update_table_sends_confirm_widen_only_when_asked():
    captured = []

    def fake_put(path, **kwargs):
        captured.append(kwargs.get("json"))
        return _resp(200, {"id": "orders", "updated": ["source_table"]})

    with patch("cli.commands.admin.api_put", side_effect=fake_put):
        plain = runner.invoke(app, ["admin", "update-table", "orders", "--source-table", "x"])
        confirmed = runner.invoke(app, ["admin", "update-table", "orders", "--source-table", "x", "--confirm-widen"])
    assert plain.exit_code == 0, plain.output
    assert confirmed.exit_code == 0, confirmed.output
    assert "confirm_widen" not in captured[0]
    assert captured[1]["confirm_widen"] is True


def test_unregister_table_sends_confirm_widen_only_when_asked():
    captured = []

    def fake_delete(path, **kwargs):
        captured.append(kwargs.get("params"))
        return _resp(204)

    with patch("cli.commands.admin.api_delete", side_effect=fake_delete):
        plain = runner.invoke(app, ["admin", "unregister-table", "orders", "--yes"])
        confirmed = runner.invoke(app, ["admin", "unregister-table", "orders", "--yes", "--confirm-widen"])
    assert plain.exit_code == 0, plain.output
    assert confirmed.exit_code == 0, confirmed.output
    assert captured == [None, {"confirm_widen": "true"}]
