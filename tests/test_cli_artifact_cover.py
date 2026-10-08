from __future__ import annotations

import base64
import json
from unittest.mock import MagicMock

import pytest

from cli.main import app
from tests._cli import CliRunner

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 16
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 16
GIF = b"GIF89a" + b"\x00" * 16
WEBP = b"RIFF\x00\x00\x00\x00WEBPVP8 " + b"\x00" * 8


def _resp(status_code: int, body: dict | None = None):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body or {}
    resp.text = ""
    return resp


@pytest.fixture(autouse=True)
def _no_share_lookup(monkeypatch):
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(404))


def _data_url(mime: str, raw: bytes) -> str:
    return f"data:{mime};base64,{base64.b64encode(raw).decode()}"


@pytest.mark.parametrize(
    ("raw", "mime", "name"),
    [
        (PNG, "image/png", "c.png"),
        (JPEG, "image/jpeg", "c.jpg"),
        (GIF, "image/gif", "c.gif"),
        (WEBP, "image/webp", "c.webp"),
    ],
)
def test_cover_set_puts_a_data_url_of_the_detected_type(monkeypatch, tmp_path, raw, mime, name):
    image = tmp_path / name
    image.write_bytes(raw)
    calls = {}

    def fake_put(path, json):
        calls["path"], calls["json"] = path, json
        return _resp(200, {"cover_source": "author", "cover_url": "/api/artifacts/A/cover?h=1"})

    monkeypatch.setattr("cli.commands.artifact.api_put", fake_put)
    result = CliRunner().invoke(app, ["artifact", "cover", "set", "A", str(image)])
    assert result.exit_code == 0, result.output
    assert calls == {"path": "/api/artifacts/A/cover", "json": {"image": _data_url(mime, raw)}}
    assert "cover_source=author" in result.output


def test_cover_set_detects_the_type_from_content_not_the_extension(monkeypatch, tmp_path):
    image = tmp_path / "misnamed.png"
    image.write_bytes(JPEG)
    calls = {}

    def fake_put(path, json):
        calls["json"] = json
        return _resp(200, {"cover_source": "author", "cover_url": "u"})

    monkeypatch.setattr("cli.commands.artifact.api_put", fake_put)
    result = CliRunner().invoke(app, ["artifact", "cover", "set", "A", str(image)])
    assert result.exit_code == 0, result.output
    assert calls["json"]["image"].startswith("data:image/jpeg;base64,")


def test_cover_set_refuses_other_formats_without_calling_the_server(monkeypatch, tmp_path):
    image = tmp_path / "logo.svg"
    image.write_bytes(b"<svg xmlns='http://www.w3.org/2000/svg'/>")
    monkeypatch.setattr("cli.commands.artifact.api_put", lambda *a, **kw: pytest.fail("server must not be called"))
    result = CliRunner().invoke(app, ["artifact", "cover", "set", "A", str(image)])
    assert result.exit_code == 2
    assert "PNG, JPEG, WebP or GIF" in result.output


def test_cover_set_json_prints_the_response(monkeypatch, tmp_path):
    image = tmp_path / "c.png"
    image.write_bytes(PNG)
    body = {"cover_source": "author", "cover_url": "u"}
    monkeypatch.setattr("cli.commands.artifact.api_put", lambda path, json: _resp(200, body))
    result = CliRunner().invoke(app, ["artifact", "cover", "set", "A", str(image), "--json"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.output) == body


def test_cover_set_reports_a_rejected_image(monkeypatch, tmp_path):
    image = tmp_path / "c.png"
    image.write_bytes(PNG)
    monkeypatch.setattr(
        "cli.commands.artifact.api_put",
        lambda path, json: _resp(400, {"error": "cover_image_invalid", "reason": "undecodable"}),
    )
    result = CliRunner().invoke(app, ["artifact", "cover", "set", "A", str(image)])
    assert result.exit_code == 1
    assert "cover_image_invalid" in result.output


def test_cover_clear_deletes_and_confirms(monkeypatch):
    calls = {}

    def fake_delete(path, **kw):
        calls["path"] = path
        return _resp(204, {})

    monkeypatch.setattr("cli.commands.artifact.api_delete", fake_delete)
    result = CliRunner().invoke(app, ["artifact", "cover", "clear", "A"])
    assert result.exit_code == 0, result.output
    assert calls["path"] == "/api/artifacts/A/cover"
    assert "cover cleared" in result.output
    as_json = CliRunner().invoke(app, ["artifact", "cover", "clear", "A", "--json"])
    assert json.loads(as_json.output) == {"cleared": True}


def test_create_with_cover_sends_it_in_the_body(monkeypatch, tmp_path):
    page = tmp_path / "p.html"
    page.write_text("<p>x</p>")
    image = tmp_path / "c.png"
    image.write_bytes(PNG)
    calls = {}

    def fake_post(path, json):
        calls["json"] = json
        return _resp(201, {"id": "A", "title": "T", "head_version": 1, "url": "https://x/p/1"})

    monkeypatch.setattr("cli.commands.artifact.api_post", fake_post)
    result = CliRunner().invoke(app, ["artifact", "create", "--html", str(page), "--cover", str(image)])
    assert result.exit_code == 0, result.output
    assert calls["json"]["cover"] == _data_url("image/png", PNG)


def test_create_with_unsupported_cover_exits_before_posting(monkeypatch, tmp_path):
    page = tmp_path / "p.html"
    page.write_text("<p>x</p>")
    image = tmp_path / "c.bmp"
    image.write_bytes(b"BM" + b"\x00" * 16)
    monkeypatch.setattr("cli.commands.artifact.api_post", lambda *a, **kw: pytest.fail("must not post"))
    result = CliRunner().invoke(app, ["artifact", "create", "--html", str(page), "--cover", str(image)])
    assert result.exit_code == 2


def test_show_mentions_the_cover_source(monkeypatch):
    row = {
        "id": "A",
        "title": "T",
        "status": "draft",
        "visibility": "instance",
        "head_version": 1,
        "cover_source": "extracted",
    }
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(200, row))
    result = CliRunner().invoke(app, ["artifact", "show", "A"])
    assert result.exit_code == 0, result.output
    assert "cover=extracted" in result.output
