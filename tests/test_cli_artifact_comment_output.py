"""`agnes artifact comment` says WHERE the comment landed (#2983): the
artifact by title and the review-page link the server now returns with a
created thread or reply — a bare thread id sent a reader looking on the
wrong document."""

from __future__ import annotations

from unittest.mock import MagicMock

from cli.main import app
from tests._cli import CliRunner


def _fake_resp(status_code: int, body: dict):
    resp = MagicMock()
    resp.status_code = status_code
    resp.json = lambda: body
    return resp


def test_comment_prints_the_artifact_title_and_link(monkeypatch):
    created = {
        "id": "pct_1",
        "kind": "document",
        "version_number": 1,
        "artifact_title": "Infra cost review",
        "url": "https://hub.example.com/p/S1/review?v=1#rv-thread-pct_1",
    }
    monkeypatch.setattr("cli.commands.artifact.api_post", lambda path, json: _fake_resp(201, created))
    result = CliRunner().invoke(app, ["artifact", "comment", "A1", "--body", "Looks right."])
    assert result.exit_code == 0, result.output
    assert "document comment pct_1 on v1 on 'Infra cost review' — open" in result.output
    assert "https://hub.example.com/p/S1/review?v=1#rv-thread-pct_1" in result.output


def test_reply_prints_the_artifact_title_and_link(monkeypatch):
    created = {
        "id": "rpl_1",
        "artifact_title": "Infra cost review",
        "url": "https://hub.example.com/p/S1/review#rv-thread-pct_1",
    }
    monkeypatch.setattr("cli.commands.artifact.api_post", lambda path, json: _fake_resp(201, created))
    result = CliRunner().invoke(app, ["artifact", "comment", "A1", "--thread", "pct_1", "--body", "Agreed."])
    assert result.exit_code == 0, result.output
    assert "thread pct_1 — reply added on 'Infra cost review'" in result.output
    assert "https://hub.example.com/p/S1/review#rv-thread-pct_1" in result.output


def test_an_older_server_without_the_pointer_still_prints(monkeypatch):
    created = {"id": "pct_2", "kind": "passage", "version_number": 3}
    monkeypatch.setattr("cli.commands.artifact.api_post", lambda path, json: _fake_resp(201, created))
    result = CliRunner().invoke(app, ["artifact", "comment", "A1", "--body", "x", "--quote", "q", "--version", "3"])
    assert result.exit_code == 0, result.output
    assert "passage comment pct_2 on v3 — open" in result.output
