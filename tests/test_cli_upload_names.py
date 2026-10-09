from __future__ import annotations

import re
from unittest.mock import patch

import httpx
import pytest

from cli.lib.upload_name import safe_upload_name
from tests._cli import CliRunner

runner = CliRunner()

SERVER_NAME_RULE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,199}$")


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Zprava ctvrtleti.csv", "Zprava_ctvrtleti.csv"),
        ("Zpráva čtvrtletí.csv", "Zprava_ctvrtleti.csv"),
        ("Bildschirmfoto 2026-09-01 um 10.15.30.png", "Bildschirmfoto_2026-09-01_um_10.15.30.png"),
        ("报告.docx", "upload.docx"),
        ("  .hidden file.txt", "hidden_file.txt"),
        ("a..b.csv", "a.b.csv"),
        ("plain-name_1.parquet", "plain-name_1.parquet"),
    ],
)
def test_safe_upload_name_matches_the_server_rule(raw, expected):
    assert safe_upload_name(raw) == expected
    assert SERVER_NAME_RULE.fullmatch(safe_upload_name(raw))


def test_safe_upload_name_bounds_the_length():
    name = safe_upload_name("x" * 500 + ".csv")
    assert len(name) == 200
    assert name.endswith(".csv")
    assert SERVER_NAME_RULE.fullmatch(name)


def test_cli_upload_sends_the_sanitized_name(tmp_path):
    from cli.main import app as cli_app

    source = tmp_path / "Zpráva čtvrtletí 2026.csv"
    source.write_text("a,b\n1,2\n")
    seen = {}

    def fake_post(path, **kwargs):
        seen["filename"] = kwargs["files"]["file"][0]
        return httpx.Response(200, json={"filename": seen["filename"], "size_bytes": 8, "workspace_path": "uploads/x"})

    with patch("cli.commands.chat.api_post", fake_post):
        result = runner.invoke(cli_app, ["chat", "upload", str(source), "--chat-id", "c1"])

    assert result.exit_code == 0, result.output
    assert seen["filename"] == "Zprava_ctvrtleti_2026.csv"


def test_mcp_upload_sends_the_sanitized_name_and_surfaces_the_server_detail(tmp_path, monkeypatch):
    pytest.importorskip("mcp", reason="mcp package not installed")
    from cli.mcp import server

    source = tmp_path / "Zpráva čtvrtletí.csv"
    source.write_text("a,b\n1,2\n")
    monkeypatch.setattr(server, "get_server_url", lambda: "http://agnes.test")
    monkeypatch.setattr(server, "get_token", lambda: "tok")
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.read()
        return httpx.Response(400, json={"detail": "server says no"})

    real_client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))

    with pytest.raises(ValueError, match="server says no"):
        server.chat_upload_file(file_path=str(source), chat_id="c1")
    assert b'filename="Zprava_ctvrtleti.csv"' in seen["body"]
