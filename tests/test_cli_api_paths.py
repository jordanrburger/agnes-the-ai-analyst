"""`cli/api_paths.py` — the one encoder for a value the CLI puts INTO a path.

Devin Review on #2529, round 11: `agnes library show|add|remove`, the upload
read-back and every `agnes chat sessions …` subcommand interpolated a
caller-supplied id straight into the request path, while the MCP tools
calling the SAME endpoints percent-encoded it. An id holding `/`, `?`, `#`
or a space broke the request or silently rerouted it.
"""

from __future__ import annotations

from unittest.mock import patch
from urllib.parse import unquote

from cli.api_paths import encode_path_value, encode_segment
from cli.main import app
from tests._cli import CliRunner

runner = CliRunner()

# Ids that are real in this product (a collection slug, a workspace file id)
# and each of the characters that breaks a raw interpolation.
_AWKWARD = ["a b", "a/b", "a?b", "a#b", "a%b", "a&b=c", "..", ".", "ä", "a+b"]


def test_encode_segment_round_trips_every_awkward_id():
    for raw in _AWKWARD:
        encoded = encode_segment(raw)
        assert "/" not in encoded, f"{raw!r} must not introduce a path separator"
        assert "?" not in encoded and "#" not in encoded
        assert unquote(encoded) == raw


def test_encode_path_value_keeps_real_separators_and_escapes_the_rest():
    """A Library plugin id is `<marketplace_id>/<plugin_name>` — that slash
    IS the separator the route's `:path` converter expects, while anything
    inside a component is escaped."""
    assert encode_path_value("mkt-x/alpha") == "mkt-x/alpha"
    assert encode_path_value("mkt x/alpha?beta") == "mkt%20x/alpha%3Fbeta"
    for raw in _AWKWARD:
        assert unquote(encode_path_value(raw).replace("%2F", "/")) == raw


def test_dot_segments_are_encoded_not_passed_through():
    """`..` in an id would be resolved before any route saw it — that is how
    an id becomes a request for a different endpoint."""
    assert encode_segment("..") == "%2E%2E"
    assert encode_segment(".") == "%2E"
    assert encode_path_value("../../admin") == "%2E%2E/%2E%2E/admin"


def test_library_show_encodes_the_kind_and_the_id():
    seen: list[str] = []
    with patch("cli.commands.library.api_get_json", side_effect=lambda path, **k: seen.append(path) or {"row": {}}):
        runner.invoke(app, ["library", "show", "files", "col id/with?awkward", "--json"])
    assert seen == ["/api/library/files/col%20id/with%3Fawkward"]


def test_library_membership_encodes_the_id():
    for verb in ("add", "remove"):
        seen: list[str] = []

        def _capture(path, *a, seen=seen, **k):
            seen.append(path)
            return {"row": {"kind": "files", "id": "x", "name": "n", "access": {}}}

        with (
            patch("cli.commands.library.api_post_json", side_effect=_capture),
            patch("cli.commands.library.api_delete", side_effect=_capture),
            patch("cli.commands.library.api_get_json", side_effect=_capture),
        ):
            runner.invoke(app, ["library", verb, "files", "col a/b", "--json"])
        assert any(p.startswith("/api/library/files/col%20a/b/membership") for p in seen), seen


def test_chat_session_subcommands_encode_the_conversation_id():
    """Every per-session write goes through the same helper."""
    cases = [
        (["chat", "sessions", "pin", "c a/b"], "/api/chat/sessions/c%20a%2Fb/pin"),
        (["chat", "sessions", "unpin", "c a/b"], "/api/chat/sessions/c%20a%2Fb/pin"),
        (["chat", "sessions", "rename", "c a/b", "T"], "/api/chat/sessions/c%20a%2Fb/title"),
        (["chat", "sessions", "archive", "c a/b"], "/api/chat/sessions/c%20a%2Fb/archived"),
        (["chat", "sessions", "unarchive", "c a/b"], "/api/chat/sessions/c%20a%2Fb/archived"),
    ]
    for argv, expected in cases:
        seen: list[str] = []
        with patch("cli.commands.chat.api_put_json", side_effect=lambda p, payload, seen=seen: seen.append(p) or {}):
            result = runner.invoke(app, [*argv, "--json"])
        assert result.exit_code == 0, result.stdout
        assert seen == [expected], f"{argv} -> {seen}"


def test_chat_session_delete_and_files_encode_the_conversation_id():
    seen: list[str] = []
    with patch("cli.commands.chat.api_delete", side_effect=lambda p, **k: seen.append(p) or {}):
        assert runner.invoke(app, ["chat", "sessions", "delete", "c a/b", "--json"]).exit_code == 0
    assert seen == ["/api/chat/sessions/c%20a%2Fb"]

    seen.clear()
    with patch("cli.commands.chat.api_get_json", side_effect=lambda p, **k: seen.append(p) or {"files": []}):
        assert runner.invoke(app, ["chat", "sessions", "files", "c a/b", "--json"]).exit_code == 0
    assert seen == ["/api/chat/sessions/c%20a%2Fb/files"]


def test_chat_file_download_encodes_the_conversation_but_not_the_query_file_id(tmp_path):
    """The file id travels as a QUERY parameter, which httpx encodes — only
    the conversation id is part of the path."""
    seen: dict = {}

    def _stream(path, dest, /, **params):
        seen["path"] = path
        seen["params"] = params
        return 0

    with patch("cli.commands.chat.api_get_stream", side_effect=_stream):
        result = runner.invoke(
            app,
            ["chat", "sessions", "files", "download", "c a/b", "out/put.txt", "--to", str(tmp_path / "f"), "--json"],
        )
    assert result.exit_code == 0, result.stdout
    assert seen["path"] == "/api/chat/sessions/c%20a%2Fb/files/download"
    assert seen["params"]["path"] == "out/put.txt", "the file id stays raw — it is a query parameter"


def test_chat_transcript_encodes_the_conversation_id():
    seen: list[str] = []

    def _get(path, **params):
        seen.append(path)
        return {"messages": [], "next_cursor": None}

    with patch("cli.commands.chat.api_get_json", side_effect=_get):
        assert runner.invoke(app, ["chat", "transcript", "c a/b", "--json"]).exit_code == 0
    assert seen and all(p.startswith("/api/chat/sessions/c%20a%2Fb/messages") for p in seen), seen
