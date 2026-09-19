"""``agnes chat suggestions`` — the CLI leg of GET /api/chat/suggestions (spec §5.4)."""

import json

from typer.testing import CliRunner

from cli.main import app

runner = CliRunner()


def test_suggestions_json_is_the_server_body(monkeypatch):
    body = {
        "items": [
            {
                "id": "summarize",
                "label": "Summarize a document",
                "icon": "doc",
                "description": "Key points from any document in your company knowledge",
                "action": {"kind": "prompt", "text": "…"},
                "sources": [],
            }
        ]
    }
    monkeypatch.setattr("cli.commands.chat.api_get_json", lambda path, **p: body)
    result = runner.invoke(app, ["chat", "suggestions", "--json"])
    assert result.exit_code == 0
    assert json.loads(result.stdout) == body


def test_plain_output_lists_labels_and_descriptions(monkeypatch):
    body = {
        "items": [
            {
                "id": "summarize",
                "label": "Summarize a document",
                "icon": "doc",
                "description": "Key points from any document in your company knowledge",
                "action": {"kind": "prompt", "text": "…"},
                "sources": [],
            },
            {
                "id": "find-owner",
                "label": "Find an owner or expert",
                "icon": "person",
                "description": "Who owns — or knows the most about — a topic, dataset, or area",
                "action": {"kind": "prompt", "text": "…"},
                "sources": [],
            },
        ]
    }
    monkeypatch.setattr("cli.commands.chat.api_get_json", lambda path, **p: body)
    result = runner.invoke(app, ["chat", "suggestions"])
    assert result.exit_code == 0
    assert "Summarize a document" in result.stdout
    assert "Key points from any document in your company knowledge" in result.stdout
    assert "Find an owner or expert" in result.stdout
    assert "Who owns — or knows the most about — a topic, dataset, or area" in result.stdout


def test_empty_and_failed_are_distinguishable(monkeypatch):
    from cli.v2_client import V2ClientError

    monkeypatch.setattr("cli.commands.chat.api_get_json", lambda path, **p: {"items": []})
    ok = runner.invoke(app, ["chat", "suggestions"])
    assert ok.exit_code == 0 and "No suggested actions yet" in ok.stdout

    def _raise(path, **p):
        raise V2ClientError(status_code=503, body={"detail": "chat_disabled"})

    monkeypatch.setattr("cli.commands.chat.api_get_json", _raise)
    failed = runner.invoke(app, ["chat", "suggestions"])
    assert failed.exit_code == 1, "a failed fetch must not read as an empty result (spec §5.4)"
