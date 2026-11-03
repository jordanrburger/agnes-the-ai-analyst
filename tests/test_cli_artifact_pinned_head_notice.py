from __future__ import annotations

from unittest.mock import MagicMock

from cli.main import app
from tests._cli import CliRunner


def _resp(body: dict):
    resp = MagicMock()
    resp.status_code = 201
    resp.json = lambda: body
    return resp


def _update(monkeypatch, tmp_path, body: dict):
    md = tmp_path / "a.md"
    md.write_text("# a")
    monkeypatch.setattr("cli.commands.artifact.api_post", lambda path, **kw: _resp(body))
    return CliRunner().invoke(app, ["artifact", "update", "A", "--markdown", str(md), "--base-version", "2"])


def test_update_tells_the_publisher_when_the_head_is_pinned(monkeypatch, tmp_path):
    result = _update(monkeypatch, tmp_path, {"number": 3, "state": "live", "head_version": 1, "head_pinned": True})
    assert result.exit_code == 0, result.output
    assert "Readers still see v1: the current version is pinned. Show the new version with: agnes artifact head A latest" in (
        result.stderr
    )


def test_update_is_silent_when_the_head_follows_the_new_version(monkeypatch, tmp_path):
    result = _update(monkeypatch, tmp_path, {"number": 3, "state": "live", "head_version": 3, "head_pinned": False})
    assert result.exit_code == 0, result.output
    assert "pinned" not in result.stderr
