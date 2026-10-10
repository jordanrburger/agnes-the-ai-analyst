from __future__ import annotations

import hashlib
from unittest.mock import patch

import httpx
import pytest

from app.api.chat_uploads import _validate_filename
from cli.lib.upload_name import safe_upload_name
from tests._cli import CliRunner

runner = CliRunner()


def _digest(raw: str) -> str:
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:6]


def _server_accepts(name: str) -> None:
    assert _validate_filename(name) == name


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("Zprava ctvrtleti.csv", "Zprava_ctvrtleti.csv"),
        ("Bildschirmfoto 2026-09-01 um 10.15.30.png", "Bildschirmfoto_2026-09-01_um_10.15.30.png"),
        ("  trimmed name.txt  ", "trimmed_name.txt"),
        ("plain-name_1.parquet", "plain-name_1.parquet"),
        ("a.b.c.csv", "a.b.c.csv"),
    ],
)
def test_a_name_the_server_accepts_is_only_whitespace_folded(raw, expected):
    assert safe_upload_name(raw) == expected
    _server_accepts(safe_upload_name(raw))


@pytest.mark.parametrize(
    "raw, readable, ext",
    [
        ("Zpráva čtvrtletí.csv", "Zprava_ctvrtleti", ".csv"),
        ("résumé.pdf", "resume", ".pdf"),
        ("报告.docx", "upload", ".docx"),
        ("  .hidden file.txt", "hidden_file", ".txt"),
        ("a..b.csv", "a.b", ".csv"),
        ("file..pdf", "file", ".pdf"),
        (".env", "env", ""),
        ("...", "upload", ""),
        ("semi;colon.csv", "semi_colon", ".csv"),
    ],
)
def test_a_name_that_needed_cleaning_gets_a_hash_of_the_original(raw, readable, ext):
    cleaned = safe_upload_name(raw)
    assert cleaned.startswith(readable)
    assert f"-{_digest(raw)}" in cleaned
    assert cleaned.endswith(ext)
    _server_accepts(cleaned)


def test_names_that_clean_to_the_same_text_stay_distinct():
    originals = ["日本語.pdf", "中文.pdf", "报告.pdf", "résumé.pdf", "resume.pdf", "résume.pdf"]
    cleaned = [safe_upload_name(raw) for raw in originals]
    assert len(set(cleaned)) == len(originals)
    for name in cleaned:
        _server_accepts(name)


def test_cleaning_the_same_name_twice_is_deterministic():
    assert safe_upload_name("Zpráva čtvrtletí.csv") == safe_upload_name("Zpráva čtvrtletí.csv")


def test_a_double_dot_between_stem_and_extension_is_collapsed():
    cleaned = safe_upload_name("file..pdf")
    assert ".." not in cleaned
    _server_accepts(cleaned)


@pytest.mark.parametrize("raw", ["x." + "y" * 300, "x." + "y" * 17, "." + "y" * 300, "x" * 500 + "." + "z" * 40])
def test_a_very_long_extension_still_gives_an_acceptable_name(raw):
    cleaned = safe_upload_name(raw)
    assert cleaned[0].isalnum()
    assert len(cleaned) <= 200
    _server_accepts(cleaned)


def test_the_extension_is_cut_to_a_sane_length():
    cleaned = safe_upload_name("x." + "y" * 300)
    assert len(cleaned.rsplit(".", 1)[1]) == 16


def test_safe_upload_name_bounds_the_length():
    name = safe_upload_name("x" * 500 + ".csv")
    assert len(name) == 200
    assert name.endswith(".csv")
    _server_accepts(name)


@pytest.mark.parametrize("raw", ["", " ", "\t\n", "\u0000", "a/b.csv", "..", "?", "\ud800.csv"])
def test_odd_names_still_give_an_acceptable_name(raw):
    _server_accepts(safe_upload_name(raw))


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
    assert seen["filename"] == f"Zprava_ctvrtleti_2026-{_digest(source.name)}.csv"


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
    assert f'filename="Zprava_ctvrtleti-{_digest(source.name)}.csv"'.encode() in seen["body"]
