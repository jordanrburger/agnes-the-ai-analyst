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


def test_register_table_sends_the_mode():
    captured = {}

    def fake_post(path, **kwargs):
        captured["json"] = kwargs.get("json")
        return _resp(201, {"id": "orders", "name": "orders"})

    with patch("cli.commands.admin.api_post", side_effect=fake_post):
        result = runner.invoke(
            app,
            [
                "admin",
                "register-table",
                "orders",
                "--source-type",
                "bigquery",
                "--bucket",
                "fin",
                "--source-table",
                "orders",
                "--enforcement-mode",
                "passthrough",
            ],
        )
    assert result.exit_code == 0, result.output
    assert captured["json"]["enforcement_mode"] == "passthrough"


def test_register_table_omits_the_mode_when_not_passed():
    captured = {}

    def fake_post(path, **kwargs):
        captured["json"] = kwargs.get("json")
        return _resp(201, {"id": "orders", "name": "orders"})

    with patch("cli.commands.admin.api_post", side_effect=fake_post):
        result = runner.invoke(
            app, ["admin", "register-table", "orders", "--source-type", "bigquery", "--bucket", "fin"]
        )
    assert result.exit_code == 0, result.output
    assert "enforcement_mode" not in captured["json"]


@pytest.mark.parametrize("mode", ["inherit", "service", "passthrough"])
def test_update_table_sends_the_mode(mode):
    captured = {}

    def fake_put(path, **kwargs):
        captured["path"] = path
        captured["json"] = kwargs.get("json")
        return _resp(200, {"id": "orders", "updated": ["enforcement_mode"]})

    with patch("cli.commands.admin.api_put", side_effect=fake_put):
        result = runner.invoke(app, ["admin", "update-table", "orders", "--enforcement-mode", mode])
    assert result.exit_code == 0, result.output
    assert captured["path"] == "/api/admin/registry/orders"
    assert captured["json"] == {"enforcement_mode": mode}


def test_update_table_rejects_an_unknown_mode():
    with patch("cli.commands.admin.api_put") as put:
        result = runner.invoke(app, ["admin", "update-table", "orders", "--enforcement-mode", "mirror"])
    assert result.exit_code == 2
    put.assert_not_called()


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


def test_connection_mode_forwards_the_widen_confirmation():
    with patch(
        "cli.commands.admin_connection.api_put",
        return_value=_resp(200, {"id": "C1", "enforcement_mode": "service"}),
    ) as put:
        result = runner.invoke(app, ["admin", "connection", "mode", "C1", "service", "--confirm-widen"])
    assert result.exit_code == 0, result.output
    assert put.call_args.kwargs["json"] == {"enforcement_mode": "service", "confirm_widen": True}


def test_connection_mode_shows_the_widen_refusal():
    detail = {
        "reason": "enforcement_mode_would_widen",
        "connection": "bigquery",
        "tables": ["bq_ue"],
        "hint": "Resend with confirm_widen=true to apply it.",
    }
    with patch("cli.commands.admin_connection.api_put", return_value=_resp(409, {"detail": detail})):
        result = runner.invoke(app, ["admin", "connection", "mode", "C1", "service"])
    assert result.exit_code == 1
    assert "enforcement_mode_would_widen" in result.output
    assert "bq_ue" in result.output


def test_connection_mode_reports_a_non_bigquery_connection():
    with patch(
        "cli.commands.admin_connection.api_put",
        return_value=_resp(422, {"detail": "enforcement_mode applies to BigQuery connections only"}),
    ):
        result = runner.invoke(app, ["admin", "connection", "mode", "K1", "passthrough"])
    assert result.exit_code == 1
    assert "BigQuery connections only" in result.output


def test_connection_remove_forwards_the_widen_confirmation():
    with patch("cli.commands.admin_connection.api_delete", return_value=_resp(204)) as delete:
        result = runner.invoke(app, ["admin", "connection", "remove", "C1", "--yes", "--confirm-widen"])
    assert result.exit_code == 0, result.output
    assert delete.call_args.kwargs["params"] == {"confirm_widen": "true"}


def test_connection_remove_sends_no_confirmation_by_default():
    with patch("cli.commands.admin_connection.api_delete", return_value=_resp(204)) as delete:
        result = runner.invoke(app, ["admin", "connection", "remove", "C1", "--yes"])
    assert result.exit_code == 0, result.output
    assert not delete.call_args.kwargs.get("params")


def test_connection_add_forwards_the_widen_confirmation():
    with patch("cli.commands.admin_connection.api_post", return_value=_resp(201, {"id": "C2"})) as post:
        result = runner.invoke(
            app,
            [
                "admin",
                "connection",
                "add",
                "--name",
                "bq2",
                "--source-type",
                "bigquery",
                "--config",
                '{"project": "p"}',
                "--default",
                "--confirm-widen",
            ],
        )
    assert result.exit_code == 0, result.output
    assert post.call_args.kwargs["json"]["confirm_widen"] is True


def test_connection_mode_rejects_inherit():
    with patch("cli.commands.admin_connection.api_get") as get:
        result = runner.invoke(app, ["admin", "connection", "mode", "C1", "inherit"])
    assert result.exit_code == 2
    get.assert_not_called()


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


def test_a_widening_refusal_names_the_tables_and_the_flag():
    detail = {
        "reason": "enforcement_mode_would_widen",
        "connection": "bigquery",
        "tables": ["bq.ops.twin"],
        "hint": "Resend with confirm_widen=true to apply it.",
    }

    with patch("cli.commands.admin.api_delete", return_value=_resp(409, {"detail": detail})):
        result = runner.invoke(app, ["admin", "unregister-table", "bq.fin.ue", "--yes"])
    assert result.exit_code == 1
    assert "bq.ops.twin" in result.output
    assert "--confirm-widen" in result.output
