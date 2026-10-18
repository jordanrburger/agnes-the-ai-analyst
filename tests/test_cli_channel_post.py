from __future__ import annotations

import json

from cli.main import app
from cli.v2_client import V2ClientError
from tests._cli import CliRunner

STORED = {"id": "msg_1", "thread_id": "th_1", "seq": 5, "author_kind": "person", "body": "hi"}


def _refuse(detail: dict):
    def call(path, payload):
        raise V2ClientError(status_code=409, body={"detail": detail})

    return call


def test_a_refusal_after_storage_prints_the_stored_message(monkeypatch):
    monkeypatch.setattr(
        "cli.commands.channel.api_post_json",
        _refuse({"code": "channel_thread_busy", "message": STORED, "turn_id": "turn_1"}),
    )
    result = CliRunner().invoke(app, ["channel", "post", "--json", "--ask", "--", "th_1", "hi"])
    assert result.exit_code == 1
    body = json.loads(result.output.strip().splitlines()[-1])
    assert body["error"] == "channel_thread_busy"
    assert body["message"] == STORED


def test_a_refusal_before_storage_prints_no_message_object(monkeypatch):
    monkeypatch.setattr("cli.commands.channel.api_post_json", _refuse({"code": "channel_sealed"}))
    result = CliRunner().invoke(app, ["channel", "post", "--json", "--", "th_1", "hi"])
    assert result.exit_code == 1
    body = json.loads(result.output.strip().splitlines()[-1])
    assert body["error"] == "channel_sealed"
    assert not isinstance(body.get("message"), dict)


def test_file_posts_the_file_content(monkeypatch, tmp_path):
    sent = {}

    def post(path, payload):
        sent.update(payload)
        return {"message": STORED, "turn": None}

    monkeypatch.setattr("cli.commands.channel.api_post_json", post)
    text_file = tmp_path / "message.txt"
    text_file.write_text("Line one\n-starts with a dash", encoding="utf-8")
    result = CliRunner().invoke(app, ["channel", "post", "--file", str(text_file), "--json", "--", "th_1"])
    assert result.exit_code == 0, result.output
    assert sent["text"] == "Line one\n-starts with a dash"

    both = CliRunner().invoke(app, ["channel", "post", "--file", str(text_file), "--", "th_1", "hi"])
    assert both.exit_code == 2


def test_an_unreadable_file_is_a_typed_error_and_sends_nothing(monkeypatch, tmp_path):
    sent = []
    monkeypatch.setattr("cli.commands.channel.api_post_json", lambda path, payload: sent.append(payload))
    bad = tmp_path / "message.txt"
    bad.write_bytes(b"\xff\xfe not utf-8 \xc3")
    result = CliRunner().invoke(app, ["channel", "post", "--file", str(bad), "--json", "--", "th_1"])
    assert result.exit_code == 1
    body = json.loads(result.output.strip().splitlines()[-1])
    assert body["error"] == "message_file_unreadable"
    assert sent == []
