from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from cli.main import app
from tests._cli import CliRunner

NOTICE = {"code": "embeds_google_hidden", "message": "Embedded Google files are shown as links here."}


def _resp(status: int, body: dict):
    resp = MagicMock()
    resp.status_code = status
    resp.json = lambda: body
    return resp


@pytest.fixture(autouse=True)
def _refs_resolve_to_themselves(monkeypatch):
    monkeypatch.setattr("cli.commands.artifact.api_get", lambda path, **kw: _resp(404, {"detail": {}}))


@pytest.mark.parametrize(
    ("argv", "target"),
    [
        (
            ["artifact", "page", "create", "A", "--title", "T", "--html", "{file}", "--markdown-source", "{md}"],
            "cli.commands.artifact_page.api_post",
        ),
        (
            ["artifact", "page", "update", "A", "ap_1", "--base-version", "1", "--html", "{file}", "--markdown-source", "{md}"],
            "cli.commands.artifact_page.api_post",
        ),
    ],
)
def test_page_commands_print_the_publish_notices_to_stderr(monkeypatch, tmp_path, argv, target):
    page = tmp_path / "p.html"
    page.write_text("<html></html>")
    source = tmp_path / "p.md"
    source.write_text("# T")
    body = {"id": "ap_1", "title": "T", "notices": [NOTICE], "published_version": 1}
    monkeypatch.setattr(target, lambda path, **kw: _resp(201, body))
    result = CliRunner().invoke(app, [part.replace("{file}", str(page)).replace("{md}", str(source)) for part in argv])
    assert result.exit_code == 0, result.output
    assert f"note: {NOTICE['message']}" in result.output


def test_page_json_output_carries_the_notices_and_prints_no_note(monkeypatch, tmp_path):
    page = tmp_path / "p.html"
    page.write_text("<html></html>")
    source = tmp_path / "p.md"
    source.write_text("# T")
    body = {"id": "ap_1", "title": "T", "notices": [NOTICE]}
    monkeypatch.setattr("cli.commands.artifact_page.api_post", lambda path, **kw: _resp(201, body))
    result = CliRunner().invoke(app, ["artifact", "page", "create", "A", "--title", "T", "--html", str(page), "--markdown-source", str(source), "--json"])
    assert result.exit_code == 0, result.output
    assert "embeds_google_hidden" in result.output
    assert "note:" not in result.output
