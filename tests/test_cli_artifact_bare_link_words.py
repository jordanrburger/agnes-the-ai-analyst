"""An agent often passes only the four words of a readable link
(`agnes artifact show aloha-good-femur-thing`); they resolve as that link."""

from __future__ import annotations

from unittest.mock import MagicMock

from cli.main import app
from tests._cli import CliRunner


def _resp(status_code: int, body: dict):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body
    resp.text = ""
    return resp


def test_bare_four_words_resolve_as_a_readable_link(monkeypatch):
    calls: list[tuple[str, dict]] = []

    def fake_get(path, **kw):
        calls.append((path, kw.get("params") or {}))
        if path.endswith("/by-code/aloha-good-femur-thing"):
            return _resp(200, {"id": "art_1", "share_id": "S1"})
        if path.endswith("/art_1"):
            return _resp(200, {"id": "art_1", "title": "Rakazo vs Agnes", "status": "draft"})
        return _resp(404, {"detail": {"error": "artifact_not_found"}})

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    result = CliRunner().invoke(app, ["artifact", "show", "aloha-good-femur-thing"])
    assert result.exit_code == 0, result.output
    assert calls[0] == ("/api/artifacts/by-code/aloha-good-femur-thing", {})
    assert "art_1" in result.output


def test_a_token_that_is_not_four_link_words_stays_an_id(monkeypatch):
    calls: list[str] = []

    def fake_get(path, **kw):
        calls.append(path)
        return _resp(404, {"detail": {"error": "artifact_not_found"}})

    monkeypatch.setattr("cli.commands.artifact.api_get", fake_get)
    CliRunner().invoke(app, ["artifact", "show", "5Zro-AX-h6tttXAIArwc18ke"])
    assert not any("/by-code/" in path for path in calls), calls
