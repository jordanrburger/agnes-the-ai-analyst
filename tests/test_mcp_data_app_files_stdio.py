from __future__ import annotations

import base64
from unittest.mock import patch

import httpx
import pytest

from cli import v2_client
from cli.mcp import server
from cli.v2_client import V2ClientError
from src.data_apps.files import MCP_UPLOAD_MAX_BYTES

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 8


def test_put_decodes_base64_and_sends_raw_bytes():
    with patch.object(server, "api_put_bytes", return_value={"path": "img/a.png", "created": True}) as put:
        result = server.data_app_file_put("demo", "img/a.png", base64.b64encode(PNG).decode(), "image/png")
    assert result["created"] is True
    put.assert_called_once_with("/api/data-apps/demo/files/img/a.png", PNG, "image/png")


def test_put_without_a_type_lets_the_server_infer_it():
    with patch.object(server, "api_put_bytes", return_value={}) as put:
        server.data_app_file_put("demo", "a.png", base64.b64encode(PNG).decode())
    assert put.call_args.args[2] == "application/octet-stream"


def test_put_refuses_hostile_path_segments():
    with patch.object(server, "api_put_bytes", return_value={}) as put:
        with pytest.raises(ValueError):
            server.data_app_file_put("demo", "../x y/.png", base64.b64encode(PNG).decode())
    put.assert_not_called()


def test_put_rejects_invalid_base64_without_calling_the_server():
    with patch.object(server, "api_put_bytes") as put, pytest.raises(ValueError, match="base64"):
        server.data_app_file_put("demo", "a.png", "not base64 !!!")
    put.assert_not_called()


def test_put_enforces_the_mcp_size_cap_before_any_request():
    too_big = base64.b64encode(b"x" * (MCP_UPLOAD_MAX_BYTES + 1)).decode()
    with patch.object(server, "api_put_bytes") as put, pytest.raises(ValueError, match="capped"):
        server.data_app_file_put("demo", "a.png", too_big)
    put.assert_not_called()


def test_put_surfaces_a_server_refusal():
    exc = V2ClientError(status_code=415, body={"detail": {"error": "content_type_not_allowed"}})
    with (
        patch.object(server, "api_put_bytes", side_effect=exc),
        pytest.raises(ValueError, match="content_type_not_allowed"),
    ):
        server.data_app_file_put("demo", "a.html", base64.b64encode(b"<html>").decode(), "text/html")


def test_list_passes_prefix_and_limit():
    with patch.object(server, "api_get_json", return_value={"files": []}) as get:
        server.data_app_files_list("demo", prefix="img", limit=5)
    get.assert_called_once_with("/api/data-apps/demo/files", prefix="img", limit=5)


def test_code_read_sends_the_file_path_as_a_query_parameter(monkeypatch):
    sent = {}

    def fake_get(url, *, headers, params, timeout):
        sent["url"], sent["params"] = url, params
        return httpx.Response(200, json={"path": "server.py"}, request=httpx.Request("GET", url))

    monkeypatch.setattr(v2_client.httpx, "get", fake_get)
    monkeypatch.setattr(v2_client, "get_server_url", lambda: "https://agnes.test")
    monkeypatch.setattr(v2_client, "_headers", lambda: {})
    assert server.data_app_code_read("demo", "server.py") == {"path": "server.py"}
    assert sent == {"url": "https://agnes.test/api/data-apps/demo/code/file", "params": {"path": "server.py"}}


def test_delete_returns_status():
    with patch.object(server, "api_delete") as delete:
        assert server.data_app_file_delete("demo", "img/a.png") == {"status": "deleted"}
    delete.assert_called_once_with("/api/data-apps/demo/files/img/a.png")


def test_delete_surfaces_the_service_token_refusal():
    exc = V2ClientError(status_code=403, body={"detail": "service_token_cannot_delete"})
    with (
        patch.object(server, "api_delete", side_effect=exc),
        pytest.raises(ValueError, match="service_token_cannot_delete"),
    ):
        server.data_app_file_delete("demo", "a.png")
