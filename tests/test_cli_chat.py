"""CLI tests for `agnes chat` — the V1c streaming terminal thin client
(Task 6) over the V1b agent-session API, plus a regression check that the
new `_ChatGroup` dispatch trick didn't break the pre-existing `agnes chat
skills` subcommand.

Mocks the HTTP layer the same way ``tests/test_cli_agent.py`` does: patch
``cli.commands.chat.api_{get,post,delete,post_sse}`` directly and invoke via
Typer's CliRunner. ``api_post_sse`` is mocked as a plain generator/iterator
over canned AG-UI event dicts (see ``app/api/agent_sse.py`` for the real
vocabulary) — no real HTTP/SSE parsing is exercised here, that's
``cli.client.api_post_sse``'s own concern (not under test in this file).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from typer.testing import CliRunner

import cli.commands.chat as chat_mod
from cli.client import AgnesTransportError
from cli.main import app

runner = CliRunner()

_ANSI_RE = __import__("re").compile(r"\x1b\[[0-9;]*m")


def _clean(s: str) -> str:
    """Strip ANSI SGR codes before asserting on help/table text.

    rich-click highlights metavars, so a literal like ``agnes chat <slug>``
    renders as ``agnes chat \\x1b[1;33m<slug>\\x1b[0m`` whenever colour is on.
    Colour is off for a non-tty locally but on under CI, so raw-``output``
    substring assertions pass locally and fail in CI. Same idiom as the
    other CLI test modules (e.g. tests/test_cli_admin_activity.py).
    """
    return _ANSI_RE.sub("", s)


@pytest.fixture(autouse=True)
def tmp_config(tmp_path, monkeypatch):
    monkeypatch.setenv("AGNES_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "config").mkdir()
    yield tmp_path


def _ok202():
    import httpx

    return httpx.Response(202, json={"delivered": True, "outcome": "accepted_local"})


class _BlockingStream:
    """A stdin stand-in that never returns a line and never hits EOF — the
    "user has typed nothing yet" state. An empty `io.StringIO` cannot model
    it: it reaches EOF immediately, which is a different thing."""

    def __init__(self):
        import threading

        self._never = threading.Event()

    def readline(self) -> str:
        self._never.wait()
        return ""


def _resp(status_code=200, json_data=None, text=""):
    r = MagicMock()
    r.status_code = status_code
    r.json.return_value = json_data if json_data is not None else {}
    r.text = text
    return r


EVENTS_HI = [
    {"type": "RUN_STARTED"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": "Hello"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": " world"},
    {"type": "TEXT_MESSAGE_END", "content": "Hello world"},
    {"type": "RUN_FINISHED"},
]

EVENTS_ERROR = [
    {"type": "TEXT_MESSAGE_CONTENT", "delta": "partial answer"},
    {"type": "RUN_ERROR", "message": "tool exploded", "code": "tool_failed"},
]

#: A turn with NO `TEXT_MESSAGE_CONTENT` deltas — only the trailing
#: `TEXT_MESSAGE_END` carries the answer. Real shape whenever the backend
#: doesn't stream incrementally (the `AGNES_RUNNER_FAKE_AGENT=1` test/dev
#: runner's `echo:` reply, or the real runner's idle-watchdog partial-save)
#: — see `tests/test_agent_stream_end_to_end.py` for the frame-level proof
#: this is what the server actually emits, not a hand-invented shape.
EVENTS_NO_DELTA = [
    {"type": "RUN_STARTED"},
    {"type": "TEXT_MESSAGE_END", "content": "echo: hi"},
    {"type": "RUN_FINISHED"},
]

#: Like `EVENTS_NO_DELTA`, but the stream emits `TEXT_MESSAGE_CONTENT`
#: deltas that are all blank/whitespace (`app/api/agent_sse.py` maps a
#: `token` frame's `text` straight to `delta`, empty string included)
#: before the trailing `TEXT_MESSAGE_END` with the real answer. Nothing
#: visible ever streamed, so the fallback print must still fire — the
#: non-empty `answer_parts` list alone must not suppress it.
EVENTS_BLANK_DELTAS_ONLY = [
    {"type": "RUN_STARTED"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": ""},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": " \n"},
    {"type": "TEXT_MESSAGE_END", "content": "echo: hi"},
    {"type": "RUN_FINISHED"},
]

#: The real runner's idle-watchdog partial-save emits the `error` frame
#: FIRST (`app/chat/runner.py` — `turn_idle_timeout`) and only THEN the
#: partial `assistant_message` + `done`, which the SSE mapper turns into
#: RUN_ERROR → TEXT_MESSAGE_END → RUN_FINISHED. A client that treats
#: RUN_ERROR as end-of-stream never sees the partial text.
EVENTS_ERROR_THEN_PARTIAL = [
    {"type": "RUN_STARTED"},
    {"type": "RUN_ERROR", "message": "no agent activity for 300s; interrupting the turn"},
    {"type": "TEXT_MESSAGE_END", "content": "partial answer so far"},
    {"type": "RUN_FINISHED"},
]


class TestOnce:
    def test_once_prints_assembled_answer_and_exits_zero(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})) as mock_post,
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)) as mock_sse,
            patch("cli.commands.chat.api_delete", return_value=_resp(204)) as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "myagent", "--once", "hi"])

        assert result.exit_code == 0
        assert "Hello world" in result.output

        # Session created against the right agent slug.
        assert mock_post.call_args_list[0].args[0] == "/api/v1/agents/myagent/sessions"
        # Turn sent to the right session with the right body.
        assert mock_sse.call_args.args[0] == "/api/v1/sessions/sess-1/messages"
        assert mock_sse.call_args.kwargs["json"] == {"input": "hi"}
        # /exit-equivalent cleanup: --once best-effort deletes the session too.
        assert mock_delete.call_args.args[0] == "/api/v1/sessions/sess-1"

    def test_once_prints_the_answer_even_when_nothing_streamed_incrementally(self):
        """HIGH: `--once` against a backend that answers without
        incremental streaming (only a trailing `TEXT_MESSAGE_END`, no
        `TEXT_MESSAGE_CONTENT` deltas — see `EVENTS_NO_DELTA`) must still
        print the real answer, not "(no answer)"."""
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_NO_DELTA)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent", "--once", "hi"])

        assert result.exit_code == 0
        assert "echo: hi" in result.output
        assert "(no answer)" not in result.output

    def test_once_prints_the_answer_when_only_blank_deltas_streamed(self):
        """Devin regression: blank/whitespace-only `TEXT_MESSAGE_CONTENT`
        deltas before the `TEXT_MESSAGE_END` must not suppress the
        fallback print — otherwise the turn exits 0 with the answer
        swallowed silently (neither the answer nor "(no answer)")."""
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_BLANK_DELTAS_ONLY)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent", "--once", "hi"])

        assert result.exit_code == 0
        assert "echo: hi" in result.output
        assert "(no answer)" not in result.output

    def test_watchdog_partial_after_run_error_is_still_shown(self):
        """The idle-watchdog partial-save arrives AFTER the error frame
        (runner emits `error` → partial `assistant_message` → `done`, i.e.
        RUN_ERROR → TEXT_MESSAGE_END → RUN_FINISHED on the wire). The
        client must drain the stream past RUN_ERROR so the partial text
        the user already earned is shown next to the error, not dropped."""
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_ERROR_THEN_PARTIAL)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent", "--once", "hi"])

        assert "partial answer so far" in result.output
        assert "no agent activity" in result.output
        assert result.exit_code != 0

    def test_run_error_event_exits_nonzero_with_rendered_message(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_ERROR)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent", "--once", "boom"])

        assert result.exit_code == 1
        assert "tool exploded" in result.output
        # The partial answer that streamed before the error is still shown.
        assert "partial answer" in result.output

    def test_once_json_dumps_full_event_list(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent", "--once", "hi", "--json"])

        assert result.exit_code == 0
        dumped = json.loads(result.output)
        assert dumped == EVENTS_HI

    def test_json_without_once_is_rejected(self):
        result = runner.invoke(app, ["chat", "myagent", "--json"])
        assert result.exit_code == 2
        assert "--once" in result.output

    def test_session_create_404_gives_helpful_error(self):
        with patch(
            "cli.commands.chat.api_post",
            return_value=_resp(404, {"detail": {"code": "agent_not_found"}}),
        ):
            result = runner.invoke(app, ["chat", "no-such-agent", "--once", "hi"])

        assert result.exit_code == 1
        assert "agnes agent list" in result.output


class TestInteractive:
    def test_stdin_lines_then_exit(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})) as mock_post,
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)) as mock_sse,
            patch("cli.commands.chat.api_delete", return_value=_resp(204)) as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "myagent"], input="hello\n/exit\n")

        assert result.exit_code == 0
        assert "Hello world" in result.output
        assert mock_post.call_args_list[0].args[0] == "/api/v1/agents/myagent/sessions"
        mock_sse.assert_called_once()
        assert mock_sse.call_args.args[0] == "/api/v1/sessions/sess-1/messages"
        assert mock_sse.call_args.kwargs["json"] == {"input": "hello"}
        # /exit best-effort deletes the session.
        assert mock_delete.call_args.args[0] == "/api/v1/sessions/sess-1"

    def test_interactive_prints_the_answer_even_when_nothing_streamed_incrementally(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_NO_DELTA)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent"], input="hi\n/exit\n")

        assert result.exit_code == 0
        assert "echo: hi" in result.output
        assert "(no answer)" not in result.output

    def test_interactive_prints_the_answer_when_only_blank_deltas_streamed(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_BLANK_DELTAS_ONLY)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent"], input="hi\n/exit\n")

        assert result.exit_code == 0
        assert "echo: hi" in result.output
        assert "(no answer)" not in result.output

    def test_eof_also_quits_and_cleans_up(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)) as mock_delete,
        ):
            # No trailing /exit — the input just runs out (EOF).
            result = runner.invoke(app, ["chat", "myagent"], input="hello\n")

        assert result.exit_code == 0
        assert mock_delete.called

    def test_blank_lines_and_empty_input_are_skipped(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)) as mock_sse,
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent"], input="\n   \nhello\n/exit\n")

        assert result.exit_code == 0
        # Only the one real message reaches the server.
        mock_sse.assert_called_once()


class TestCtrlC:
    """C7: Ctrl-C mid-stream must stop consuming, best-effort cancel, and
    return cleanly — never propagate and never leave a half-read stream.
    Exercised directly against ``_send_turn`` (unit level) since that's
    the exact seam the SIGINT lands in — simulating a `KeyboardInterrupt`
    partway through consuming the mocked event generator is the cleanest
    way to pin this down without fighting real OS signal delivery in a
    test process.
    """

    def test_keyboard_interrupt_mid_stream_cancels_and_returns_cleanly(self):
        cancel_calls = []

        def fake_sse(path, json=None, **_kwargs):
            yield {"type": "TEXT_MESSAGE_CONTENT", "delta": "partial"}
            raise KeyboardInterrupt()

        def fake_post(path, **kwargs):
            cancel_calls.append(path)
            return _resp(202, {})

        with (
            patch("cli.commands.chat.api_post_sse", side_effect=fake_sse),
            patch("cli.commands.chat.api_post", side_effect=fake_post),
        ):
            # No exception should escape — this is the "never a wedged
            # terminal" requirement: a caller (the REPL loop) can call this
            # and keep going.
            result = chat_mod._send_turn("sess-1", "hi", live_render=False)

        assert result.cancelled is True
        assert result.answer == "partial"
        assert cancel_calls == ["/api/v1/sessions/sess-1/cancel"]

    def test_ctrl_c_in_repl_loop_does_not_crash_the_process(self):
        """End-to-end: a turn that raises KeyboardInterrupt mid-stream inside
        the interactive loop must be caught, cancel posted, and the REPL
        must keep running (reach the next prompt and honor /exit) rather
        than letting the interrupt escape to Click's top-level handler."""

        call_count = {"n": 0}

        def fake_sse(path, json=None, **_kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                yield {"type": "TEXT_MESSAGE_CONTENT", "delta": "partial"}
                raise KeyboardInterrupt()
            yield from EVENTS_HI

        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})) as mock_post,
            patch("cli.commands.chat.api_post_sse", side_effect=fake_sse),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent"], input="first\nsecond\n/exit\n")

        assert result.exit_code == 0
        assert "Cancelled" in result.output
        assert "Hello world" in result.output
        # One session-create call, then the two turns (cancel POST is a
        # separate call to the same mocked api_post, so >= 3 calls total).
        assert mock_post.call_args_list[0].args[0] == "/api/v1/agents/myagent/sessions"


class TestChatCost:
    """`agnes chat cost <chat_id>` — the self-service CLI counterpart of
    `GET /api/chat/sessions/{chat_id}/cost` (TEAG-28)."""

    def test_cost_prints_the_summary_table(self):
        payload = {
            "window": "all",
            "totals": {
                "cost_usd": 3.0,
                "input_tokens": 1_000_000,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_creation_tokens": 0,
                "cached_input_share": 0.0,
            },
            "sessions": [
                {
                    "session_id": "chat_1",
                    "model": "claude-sonnet-5",
                    "messages": 2,
                    "cost_usd": 3.0,
                    "cache_accounting": "recorded",
                }
            ],
            "notes": [],
        }
        with patch("cli.commands.chat.api_get", return_value=_resp(200, payload)) as mock_get:
            result = runner.invoke(app, ["chat", "cost", "chat_1"])

        assert result.exit_code == 0, result.output
        assert mock_get.call_args.args[0] == "/api/chat/sessions/chat_1/cost"
        assert mock_get.call_args.kwargs["params"] == {"window": "all"}
        assert "chat_1" in result.output
        assert "$3.0000" in result.output

    def test_cost_json_dumps_raw_payload(self):
        payload = {"window": "all", "totals": {}, "sessions": [], "notes": []}
        with patch("cli.commands.chat.api_get", return_value=_resp(200, payload)):
            result = runner.invoke(app, ["chat", "cost", "chat_1", "--json"])
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == payload

    def test_cost_rejects_a_bad_window(self):
        result = runner.invoke(app, ["chat", "cost", "chat_1", "--window", "forever"])
        assert result.exit_code != 0
        assert "window must be" in result.output

    def test_cost_404_is_a_clean_error(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(404, {"detail": "not found"})):
            result = runner.invoke(app, ["chat", "cost", "chat_nonexistent"])
        assert result.exit_code != 0
        assert "chat_nonexistent" in result.output

    def test_cost_501_hints_at_postgres(self):
        with patch(
            "cli.commands.chat.api_get",
            return_value=_resp(501, {"error": "requires_postgres_backend"}),
        ):
            result = runner.invoke(app, ["chat", "cost", "chat_1"])
        assert result.exit_code != 0
        assert "Postgres" in result.output


class TestSkillsRegression:
    """`_ChatGroup.parse_args` redirects any unrecognized first token to
    the hidden `_repl` command — this locks down that a REGISTERED
    subcommand name (`skills`) still dispatches normally instead of being
    swallowed as an agent slug."""

    def test_chat_skills_still_dispatches_to_the_catalog_command(self):
        with patch(
            "cli.commands.chat.api_get",
            return_value=_resp(200, {"skills": [], "commands": []}),
        ) as mock_get:
            result = runner.invoke(app, ["chat", "skills"])

        assert result.exit_code == 0
        assert mock_get.call_args.args[0] == "/api/chat/skills"
        assert "No skills or commands available." in result.output


EVENTS_TRUNCATED_AFTER_CONTENT = [
    {"type": "RUN_STARTED"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": "partial answer"},
    # Stream ends here — no RUN_FINISHED / RUN_ERROR. Simulates
    # `_event_stream` breaking on `StopAsyncIteration` (sandbox died) or a
    # mid-stream connection drop; the two are indistinguishable on the wire.
]

EVENTS_TRUNCATED_NO_CONTENT = [
    {"type": "RUN_STARTED"},
    # Stream ends immediately — no content ever arrived, no terminal event.
]


class TestTruncatedStream:
    """HIGH 1: a stream that ends without RUN_FINISHED/RUN_ERROR must never
    be reported as a successful turn, whether or not partial content
    streamed first."""

    def test_once_truncated_after_content_exits_nonzero_and_reports_it(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_TRUNCATED_AFTER_CONTENT)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent", "--once", "hi"])

        assert result.exit_code != 0
        # The partial answer that did stream is still shown...
        assert "partial answer" in result.output
        # ...but it must not read as a clean, successful turn.
        assert "(no answer)" not in result.output
        assert "stream ended without a terminal event" in result.output

    def test_once_truncated_with_no_content_exits_nonzero_not_no_answer(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_TRUNCATED_NO_CONTENT)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent", "--once", "hi"])

        # This is the exact regression the reviewer reproduced: an empty,
        # truncated turn must not silently exit 0 as "(no answer)".
        assert result.exit_code != 0
        assert "(no answer)" not in result.output
        assert "stream ended without a terminal event" in result.output

    def test_interactive_truncated_turn_renders_error_and_keeps_repl_alive(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})) as mock_post,
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_TRUNCATED_AFTER_CONTENT)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)) as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "myagent"], input="hello\n/exit\n")

        assert result.exit_code == 0
        assert "stream ended without a terminal event" in result.output
        assert "(no answer)" not in result.output
        # The session is only cleaned up on the deliberate /exit, not
        # mid-loop because of the truncated turn.
        assert mock_post.call_args_list[0].args[0] == "/api/v1/agents/myagent/sessions"
        assert mock_delete.call_args.args[0] == "/api/v1/sessions/sess-1"


class TestTransportErrorSurvival:
    """MEDIUM 2: a transient transport error must not kill the interactive
    REPL or delete the session mid-conversation; `--once` still exits
    non-zero since there's no next prompt to preserve."""

    def test_interactive_transport_error_keeps_session_and_prompt_alive(self):
        call_count = {"n": 0}

        def fake_sse(path, json=None, **_kwargs):
            call_count["n"] += 1
            if call_count["n"] == 1:
                raise AgnesTransportError("Server didn't respond within the read timeout (30s).")
            yield from EVENTS_HI

        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})) as mock_post,
            patch("cli.commands.chat.api_post_sse", side_effect=fake_sse),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)) as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "myagent"], input="first\nsecond\n/exit\n")

        # The whole process must exit cleanly via /exit, not crash out of
        # the transport error.
        assert result.exit_code == 0
        assert "read timeout" in result.output
        assert "Hello world" in result.output  # second turn still went through
        assert call_count["n"] == 2
        # Session created once and only deleted on the deliberate /exit —
        # not torn down by the mid-conversation transport blip.
        assert mock_post.call_args_list[0].args[0] == "/api/v1/agents/myagent/sessions"
        assert mock_delete.call_args.args[0] == "/api/v1/sessions/sess-1"

    def test_once_transport_error_exits_nonzero(self):
        def fake_sse(path, json=None, **_kwargs):
            raise AgnesTransportError("Can't reach the agnes server.")
            yield  # pragma: no cover - unreachable, makes this a generator

        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", side_effect=fake_sse),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)) as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "myagent", "--once", "hi"])

        assert result.exit_code != 0
        assert "Can't reach the agnes server" in result.output
        assert mock_delete.call_args.args[0] == "/api/v1/sessions/sess-1"


class TestDoubleCtrlC:
    """LOW 8: a second Ctrl-C landing on the best-effort `/cancel` POST
    (during the handler for the first one) must not escape and crash the
    REPL — it's swallowed the same as the first."""

    def test_second_keyboard_interrupt_during_cancel_does_not_escape(self):
        def fake_sse(path, json=None, **_kwargs):
            yield {"type": "TEXT_MESSAGE_CONTENT", "delta": "partial"}
            raise KeyboardInterrupt()

        def fake_post(path, **kwargs):
            # Simulates the second Ctrl-C landing while `_best_effort_cancel`'s
            # own POST is in flight.
            raise KeyboardInterrupt()

        with (
            patch("cli.commands.chat.api_post_sse", side_effect=fake_sse),
            patch("cli.commands.chat.api_post", side_effect=fake_post),
        ):
            result = chat_mod._send_turn("sess-1", "hi", live_render=False)

        assert result.cancelled is True
        assert result.answer == "partial"


class TestGroupHelpDiscoverability:
    """MEDIUM 3: `agnes chat --help` must surface the REPL usage line and
    the disconnect-≠-cancel / paused-TTL caveats without the caller
    already knowing to dig into the hidden `_repl` command's own help."""

    def test_group_help_shows_repl_usage_and_caveats(self):
        result = runner.invoke(app, ["chat", "--help"])

        out = _clean(result.output)
        assert result.exit_code == 0
        assert "agnes chat <slug>" in out
        assert "--once" in out
        assert "--agent" in out
        assert "disconnect" in out.lower() or "does not stop the run" in out.lower()
        assert "paused" in out.lower()


class TestAgentEscapeHatch:
    """LOW 5: `agnes chat --agent <slug>` always addresses an agent, even
    when <slug> collides with a real subcommand name (`skills`)."""

    def test_agent_flag_routes_to_repl_even_for_a_slug_named_skills(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})) as mock_post,
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "--agent", "skills", "--once", "hi"])

        assert result.exit_code == 0
        assert mock_post.call_args_list[0].args[0] == "/api/v1/agents/skills/sessions"

    def test_agent_flag_equals_form_also_works(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})) as mock_post,
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "--agent=myagent", "--once", "hi"])

        assert result.exit_code == 0
        assert mock_post.call_args_list[0].args[0] == "/api/v1/agents/myagent/sessions"


#: The sandbox workspace prompt asks the agent to end every answer with a
#: fenced ```next_actions trailer; the web chat lifts it into one-click
#: buttons. `agnes chat` is the one AG-UI client that puts the stream in
#: front of a HUMAN, so it strips the trailer at render time — the wire
#: format itself (and `--once --json`) deliberately stays raw for
#: programmatic callers, the same line `app.chat.sources.strip_block`
#: draws for the sources fence. Deltas split mid-fence on purpose: the
#: SSE mapper forwards the runner's token chunks verbatim, which can cut
#: anywhere.
_TRAILER_ANSWER = "Revenue was 4.2M.\n\n```next_actions\n- Break it down by country\n```"

EVENTS_TRAILER_SPLIT = [
    {"type": "RUN_STARTED"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": "Revenue was 4.2M.\n\n``"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": "`next_ac"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": "tions\n- Break it down by country\n"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": "```"},
    {"type": "TEXT_MESSAGE_END", "content": _TRAILER_ANSWER},
    {"type": "RUN_FINISHED"},
]

EVENTS_TRAILER_IN_END_ONLY = [
    {"type": "RUN_STARTED"},
    {"type": "TEXT_MESSAGE_END", "content": _TRAILER_ANSWER},
    {"type": "RUN_FINISHED"},
]

EVENTS_TRAILER_UNTERMINATED = [
    {"type": "RUN_STARTED"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": "Answer.\n\n```next_actions\n- half"},
    {"type": "RUN_FINISHED"},
]

EVENTS_ORDINARY_CODE_FENCE = [
    {"type": "RUN_STARTED"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": "See:\n\n``"},
    {"type": "TEXT_MESSAGE_CONTENT", "delta": "`sql\nSELECT 1\n```\n"},
    {"type": "TEXT_MESSAGE_END", "content": "See:\n\n```sql\nSELECT 1\n```"},
    {"type": "RUN_FINISHED"},
]


class TestNextActionsTrailer:
    def _run_once(self, events, *extra_args):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(events)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            return runner.invoke(app, ["chat", "myagent", "--once", "hi", *extra_args])

    def test_streamed_trailer_never_reaches_the_terminal(self):
        result = self._run_once(EVENTS_TRAILER_SPLIT)
        assert result.exit_code == 0
        assert "Revenue was 4.2M." in result.output
        assert "next_actions" not in result.output
        assert "Break it down by country" not in result.output

    def test_fallback_print_strips_the_trailer_too(self):
        """The no-deltas shape (fake runner, watchdog partial-save) prints
        TEXT_MESSAGE_END.content directly — same strip applies."""
        result = self._run_once(EVENTS_TRAILER_IN_END_ONLY)
        assert result.exit_code == 0
        assert "Revenue was 4.2M." in result.output
        assert "next_actions" not in result.output

    def test_an_unterminated_opener_is_not_a_block_and_is_shown(self):
        """Same rule as every other implementation of this fence: stripping
        an unterminated opener would eat a truncated answer's tail."""
        result = self._run_once(EVENTS_TRAILER_UNTERMINATED)
        assert "```next_actions" in result.output
        assert "- half" in result.output

    def test_an_ordinary_code_fence_streams_through(self):
        result = self._run_once(EVENTS_ORDINARY_CODE_FENCE)
        assert "```sql" in result.output
        assert "SELECT 1" in result.output

    def test_once_json_keeps_the_raw_wire_format(self):
        """--json is the programmatic surface — exactly the caller the
        machine-readable trailer exists for. No strip."""
        result = self._run_once(EVENTS_TRAILER_SPLIT, "--json")
        assert result.exit_code == 0
        assert "next_actions" in result.output


class TestSessionHelpers:
    def test_open_session_returns_id(self):
        with patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "s1"})):
            assert chat_mod._open_session("bot") == ("s1", None)

    def test_open_session_404_includes_agent_list_hint(self):
        with patch("cli.commands.chat.api_post", return_value=_resp(404, {"detail": {"code": "agent_not_found"}})):
            sid, err = chat_mod._open_session("bot")
        assert sid is None
        status, _body, msg = err
        assert status == 404 and "agnes agent list" in msg

    def test_resume_session_returns_body(self):
        body = {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": []}
        with patch("cli.commands.chat.api_get", return_value=_resp(200, body)) as g:
            assert chat_mod._resume_session("s1") == (body, None)
        assert g.call_args.args[0] == "/api/v1/sessions/s1"

    def test_interactive_resume_does_not_delete_on_exit(self):
        with (
            patch(
                "cli.commands.chat.api_get",
                return_value=_resp(200, {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": []}),
            ),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete") as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "--session", "s1"], input="hello\n/exit\n")
        assert result.exit_code == 0, result.output
        assert "Hello world" in result.output
        mock_delete.assert_not_called()

    def test_interactive_resume_prints_persisted_history_before_prompt(self):
        messages = [
            {
                "id": "m1",
                "role": "user",
                "content": "hi there",
                "tool_calls": None,
                "created_at": "2026-01-01T00:00:00",
            },
            {
                "id": "m2",
                "role": "assistant",
                "content": "hello back",
                "tool_calls": None,
                "created_at": "2026-01-01T00:00:01",
            },
        ]
        with (
            patch(
                "cli.commands.chat.api_get",
                return_value=_resp(
                    200, {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": messages}
                ),
            ),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete"),
        ):
            result = runner.invoke(app, ["chat", "--session", "s1"], input="/exit\n")
        assert result.exit_code == 0, result.output
        output = _clean(result.output)
        assert "Resuming with 2 earlier message(s)" in output
        you_idx = output.index("you: hi there")
        agnes_idx = output.index("agnes: hello back")
        assert you_idx < agnes_idx

    def test_interactive_resume_caps_history_to_last_20(self):
        messages = [
            {
                "id": f"m{i}",
                "role": "user" if i % 2 == 0 else "assistant",
                "content": f"message {i}",
                "tool_calls": None,
                "created_at": f"2026-01-01T00:00:{i:02d}",
            }
            for i in range(25)
        ]
        with (
            patch(
                "cli.commands.chat.api_get",
                return_value=_resp(
                    200, {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": messages}
                ),
            ),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete"),
        ):
            result = runner.invoke(app, ["chat", "--session", "s1"], input="/exit\n")
        assert result.exit_code == 0, result.output
        output = _clean(result.output)
        assert "Resuming with the last 20 of 25 earlier messages" in output
        assert "message 4" not in output  # message index 4 (5th overall) is outside the last 20
        assert "message 5" in output
        assert "message 24" in output

    def test_interactive_resume_no_messages_prints_no_resuming_line(self):
        with (
            patch(
                "cli.commands.chat.api_get",
                return_value=_resp(200, {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": []}),
            ),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete"),
        ):
            result = runner.invoke(app, ["chat", "--session", "s1"], input="/exit\n")
        assert result.exit_code == 0, result.output
        assert "Resuming with" not in result.output

    def test_interactive_resume_skips_empty_content_message(self):
        messages = [
            {"id": "m1", "role": "assistant", "content": "", "tool_calls": [{"name": "search"}], "created_at": "t"},
            {"id": "m2", "role": "user", "content": "real message", "tool_calls": None, "created_at": "t2"},
        ]
        with (
            patch(
                "cli.commands.chat.api_get",
                return_value=_resp(
                    200, {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": messages}
                ),
            ),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete"),
        ):
            result = runner.invoke(app, ["chat", "--session", "s1"], input="/exit\n")
        assert result.exit_code == 0, result.output
        output = _clean(result.output)
        assert "Resuming with 2 earlier message(s)" in output
        assert "agnes: " not in output
        assert "you: real message" in output

    def test_interactive_resume_strips_next_actions_trailer_from_assistant_content(self):
        messages = [
            {
                "id": "m1",
                "role": "assistant",
                "content": "here you go\n```next_actions\n- a\n- b\n```",
                "tool_calls": None,
                "created_at": "t",
            },
        ]
        with (
            patch(
                "cli.commands.chat.api_get",
                return_value=_resp(
                    200, {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": messages}
                ),
            ),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete"),
        ):
            result = runner.invoke(app, ["chat", "--session", "s1"], input="/exit\n")
        assert result.exit_code == 0, result.output
        output = _clean(result.output)
        assert "agnes: here you go" in output
        assert "next_actions" not in output
        assert "- a" not in output
        assert "- b" not in output


class TestDispatchAndFlags:
    def test_leading_session_option_is_forwarded_to_repl(self):
        with (
            patch(
                "cli.commands.chat.api_get",
                return_value=_resp(200, {"session_id": "s1", "agent_id": "a1", "state": "active", "messages": []}),
            ),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete") as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "--session=s1"], input="hi\n/exit\n")
        assert result.exit_code == 0, result.output
        mock_delete.assert_not_called()

    @pytest.mark.parametrize(
        "argv",
        [
            ["chat", "bot", "--session", "s1"],
            ["chat", "--agent", "bot", "--session", "s1"],
            ["chat", "bot", "--jsonl", "--once", "x"],
            ["chat", "bot", "--jsonl", "--json"],
            ["chat", "bot", "--protocol", "1"],
            ["chat"],
        ],
    )
    def test_invalid_flag_combinations_exit_2(self, argv):
        result = runner.invoke(app, argv)
        assert result.exit_code == 2, result.output

    def test_jsonl_with_once_message(self):
        result = runner.invoke(app, ["chat", "bot", "--jsonl", "--once", "x"])
        assert "--jsonl cannot be combined with --once or --json." in _clean(result.output)


SESSION_ROWS = [
    {
        "id": "s-pinned",
        "surface": "web",
        "title": "Pinned one",
        "started_at": "2026-09-01T10:00:00+00:00",
        "last_message_at": "2026-09-02T10:00:00+00:00",
        "message_count": 4,
        "paused": False,
        "agent_id": "a1",
        "pinned": True,
        "pinned_at": "2026-09-03T00:00:00+00:00",
    },
    {
        "id": "s-web",
        "surface": "web",
        "title": "No agent",
        "started_at": "2026-09-05T10:00:00+00:00",
        "last_message_at": "2026-09-05T10:05:00+00:00",
        "message_count": 2,
        "paused": False,
        "agent_id": None,
        "pinned": False,
        "pinned_at": None,
    },
    {
        "id": "s-api",
        "surface": "api",
        "title": None,
        "started_at": "2026-09-04T10:00:00+00:00",
        "last_message_at": None,
        "message_count": 0,
        "paused": True,
        "agent_id": "a1",
        "pinned": False,
        "pinned_at": None,
    },
]


class TestSessionsCommand:
    def test_json_prints_server_rows_verbatim(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(200, SESSION_ROWS)) as g:
            result = runner.invoke(app, ["chat", "sessions", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.output) == SESSION_ROWS
        assert g.call_args.args[0] == "/api/chat/sessions"

    def test_limit_slices_client_side_in_server_order(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(200, SESSION_ROWS)):
            result = runner.invoke(app, ["chat", "sessions", "--json", "--limit", "2"])
        # `--json` stdout stays a bare array even when `--limit` truncates —
        # the disclosure goes to stderr instead (command-UX rule: no silent
        # partial scope).
        assert [r["id"] for r in json.loads(result.stdout)] == ["s-pinned", "s-web"]
        assert result.stderr.strip() == "note: showing 2 of 3 conversations (--limit)"

    def test_limit_below_total_adds_trailer_to_human_output(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(200, SESSION_ROWS)):
            result = runner.invoke(app, ["chat", "sessions", "--limit", "2"])
        out = _clean(result.stdout)
        assert out.rstrip().endswith("source: server (showing 2 of 3)")

    def test_limit_at_or_above_total_is_not_truncated(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(200, SESSION_ROWS)):
            result = runner.invoke(app, ["chat", "sessions", "--limit", "10"])
        assert result.stderr == ""
        out = _clean(result.stdout)
        assert out.rstrip().endswith("source: server")
        assert "showing" not in out

    def test_human_output_has_columns_and_source_trailer(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(200, SESSION_ROWS)):
            result = runner.invoke(app, ["chat", "sessions"])
        out = _clean(result.output)
        assert "ID" in out and "AGENT_ID" in out and "TITLE" in out and "SURFACE" in out
        assert "s-web" in out and "(none)" in out  # agent_id null rendered as (none)
        assert out.rstrip().endswith("source: server")

    def test_help_documents_the_server_only_scope_exemption(self):
        """Devin review: a read command without `--scope` must document the
        exemption (command-UX playbook, "Server-only reads") rather than
        grow a scope flag whose `local` value could never work."""
        result = runner.invoke(app, ["chat", "sessions", "--help"])
        out = _clean(result.stdout)
        assert "Server-only" in out and "agnes pull" in out
        assert runner.invoke(app, ["chat", "sessions", "--scope", "server"]).exit_code != 0

    def test_help_states_the_interim_local_slice(self):
        """Devin round 4: `--limit` slices client-side because the route takes
        no limit/cursor yet. That is a documented interim, not a silent
        partial scope — the help says so and the output discloses the cut."""
        result = runner.invoke(app, ["chat", "sessions", "--help"])
        out = _clean(result.stdout)
        assert "Interim" in out and "server-side paging" in out

    def test_empty_hints_next_step(self):
        with patch("cli.commands.chat.api_get", return_value=_resp(200, [])):
            result = runner.invoke(app, ["chat", "sessions"])
        assert "agnes chat <slug>" in _clean(result.output)

    def test_agent_named_sessions_is_reachable_via_agent_flag(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "s1"})) as p,
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "--agent", "sessions"], input="/exit\n")
        assert result.exit_code == 0
        assert p.call_args.args[0] == "/api/v1/agents/sessions/sessions"


class TestQuestionAnswerSerialization:
    """The REPL must send exactly what the web composer sends — answers keyed
    by question text, multi-select labels joined with ", " — or a turn
    answered from the terminal and one answered in the browser feed the model
    different strings for the same choice."""

    QUESTION = {
        "question": "Which environment?",
        "header": "Target",
        "options": [{"label": "staging"}, {"label": "prod"}, {"label": "dev"}],
        "multiSelect": True,
    }

    def test_single_pick_by_number_yields_the_label(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "2") == "prod"

    def test_multi_select_joins_labels_with_comma_space(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "1,3") == "staging, dev"

    def test_single_select_keeps_only_the_first_pick(self):
        from cli.commands.chat import _question_answer_from_line

        single = {**self.QUESTION, "multiSelect": False}
        assert _question_answer_from_line(single, "1,3") == "staging"

    def test_free_text_is_used_verbatim(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "somewhere else") == "somewhere else"

    def test_an_out_of_range_number_is_free_text_not_a_silent_drop(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "9") == "9"

    def test_an_empty_line_is_no_answer(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "") is None

    def test_the_join_matches_chat_js(self):
        # Source-level pin, same spirit as the emitter/mapper drift guard:
        # the web composer's `answerOf` is the definition of this format, and
        # a change there must fail here rather than silently split the two
        # surfaces.
        import pathlib

        src = (pathlib.Path(__file__).resolve().parents[1] / "app/web/static/js/chat.js").read_text(encoding="utf-8")
        assert 'return parts.join(", ");' in src, "chat.js changed how multi-select answers are joined"
        assert 'const key = String((q && q.question) || "");' in src, "chat.js changed the answers key"


class TestLineSource:
    def test_lines_are_published_once_and_in_order(self):
        import io

        from cli.commands.chat import _LineSource

        src = _LineSource(stream=io.StringIO("one\ntwo\n"))
        assert src.read(timeout=2) == "one"
        assert src.read(timeout=2) == "two"
        assert src.read(timeout=2) is None  # EOF
        assert src.read(timeout=2) is None  # EOF is sticky

    def test_a_timed_out_reader_leaves_the_next_line_for_the_prompt(self):
        """The whole point: a card owner that gave up waiting must leave the
        user's next command queued for the prompt, not consumed. With one
        reader thread and a queue this is structural — a consumer that stops
        calling `read()` simply stops taking."""
        import io
        import queue

        from cli.commands.chat import _LineSource

        # A source nobody has typed into yet: `read` times out rather than
        # inventing a line.
        never_typed = _LineSource(stream=_BlockingStream())
        with pytest.raises(queue.Empty):
            never_typed.read(timeout=0.05)

        # And a line that WAS typed stays queued until someone takes it —
        # exactly once, by whoever is entitled to it.
        typed = _LineSource(stream=io.StringIO("for-the-prompt\n"))
        assert typed.read(timeout=2) == "for-the-prompt"

    def test_real_stdin_reads_via_input_and_a_blank_line_is_not_eof(self, monkeypatch):
        """Final review Important 5: the single reader thread reads the real
        terminal through `input()` (readline-backed) rather than a bare
        `readline()`, to keep GNU readline line-editing. `input()` already
        strips the trailing newline, so a genuinely blank `Enter` press comes
        back as `""` — the exact string `_LineSource` used to treat as its
        own EOF sentinel when driven by `readline()`. Constructing this
        directly (rather than only through the CliRunner-level regression
        test) pins the fix at the unit the bug actually lived in: a blank
        line must still reach the queue as `""`, not be swallowed as EOF."""
        import io

        from cli.commands.chat import _LineSource

        monkeypatch.setattr("sys.stdin", io.StringIO("\nhello\n"))
        src = _LineSource()
        try:
            assert src.read(timeout=2) == ""  # the blank line — NOT EOF
            assert src.read(timeout=2) == "hello"
            assert src.read(timeout=2) is None  # real EOF, now and stays
            assert src.read(timeout=2) is None
        finally:
            src.close()


class TestApprovalCardPrompt:
    def _events(self):
        return [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "rm -rf /work/tmp",
                "reason": "destructive",
                "timeout_seconds": 5,
            },
            {"type": "APPROVAL_RESOLVED", "request_id": "appr-1", "decision": "allow"},
            {"type": "TEXT_MESSAGE_END", "content": "done"},
            {"type": "RUN_FINISHED"},
        ]

    def test_a_typed_allow_is_posted_and_the_card_closes(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted: list[tuple[str, dict]] = []
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        result = _send_turn(
            "s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("a\n"))
        )
        assert result.error is None
        assert posted and posted[0][0] == "/api/v1/sessions/s1/approvals/appr-1"
        assert posted[0][1] == {"decision": "allow"}
        out = capsys.readouterr().out
        assert "Bash" in out and "rm -rf /work/tmp" in out and "[a]llow" in out

    def test_an_interactive_turn_asks_the_server_for_interactivity(self, monkeypatch):
        """Rendering a card the server was never told to raise is a REPL that
        prompts for something that can no longer arrive."""
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        seen: list[dict] = []

        def _capture(path, json=None, **kw):
            seen.append(json)
            return iter([{"type": "RUN_FINISHED"}])

        monkeypatch.setattr(chat_mod, "api_post_sse", _capture)
        # `interactive=True` with no `source` cannot render or answer a
        # single card, so the request itself must not claim interactivity
        # either (review round 1, finding 9) — a real caller always pairs
        # the two, as `_run_interactive` does.
        _send_turn("s1", "go", live_render=False, interactive=True, source=_LineSource(stream=io.StringIO("")))
        assert seen == [{"input": "go", "interactive": True}]

        seen.clear()
        _send_turn("s1", "go", live_render=False, interactive=True)
        assert seen == [{"input": "go"}], "interactive=True with no source to answer cards must not claim it either"

        seen.clear()
        _send_turn("s1", "go", live_render=False)
        assert seen == [{"input": "go"}], "a non-interactive turn must send the request it always sent"

    def test_non_tty_never_prompts(self, monkeypatch, capsys):
        import cli.commands.chat as chat_mod
        from cli.commands.chat import _send_turn

        posted = []
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append(path) or _ok202())

        _send_turn("s1", "go", live_render=True, interactive=False)
        assert posted == [], "a non-interactive turn must never answer a card"

    def test_eof_during_a_card_denies_it(self, monkeypatch):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("")))
        assert posted and posted[0][1] == {"decision": "deny"}

    def test_a_resolution_closes_the_card_before_its_deadline(self, monkeypatch):
        """The card is retired by its matching *_RESOLVED — the owner must not
        keep holding the line queue after that, or it eats the next command."""
        import io
        import time

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "x",
                "reason": "r",
                "timeout_seconds": 600,
            },
            # Someone else (the web client) answered it.
            {"type": "APPROVAL_RESOLVED", "request_id": "appr-1", "decision": "allow"},
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: _ok202())

        source = _LineSource(stream=io.StringIO("next command\n"))
        started = time.monotonic()
        _send_turn("s1", "go", live_render=True, interactive=True, source=source)
        assert time.monotonic() - started < 5, "the turn waited for the card's 600s deadline"
        assert source.read(timeout=2) == "next command", "the abandoned owner ate the next line"

    def test_a_terminal_event_retires_an_open_card(self, monkeypatch):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "x",
                "reason": "r",
                "timeout_seconds": 600,
            },
            {"type": "RUN_ERROR", "message": "the sandbox died", "code": "engine_gone"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: _ok202())

        source = _LineSource(stream=io.StringIO("next command\n"))
        result = _send_turn("s1", "go", live_render=True, interactive=True, source=source)
        assert result.error == "the sandbox died"
        assert source.read(timeout=2) == "next command"

    def test_ctrl_c_during_a_card_cancels_the_whole_turn(self, monkeypatch):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        def _raising_stream(*_a, **_k):
            yield {"type": "RUN_STARTED"}
            yield {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "x",
                "reason": "r",
                "timeout_seconds": 600,
            }
            raise KeyboardInterrupt

        cancels = []
        monkeypatch.setattr(chat_mod, "_iter_turn_events", _raising_stream)
        monkeypatch.setattr(chat_mod, "_best_effort_cancel", lambda sid: cancels.append(sid))

        source = _LineSource(stream=io.StringIO("next command\n"))
        result = _send_turn("s1", "go", live_render=True, interactive=True, source=source)
        assert result.cancelled is True
        assert cancels == ["s1"], "Ctrl-C keeps its whole-turn cancel semantics"
        assert source.read(timeout=2) == "next command"


class TestQuestionCardPrompt:
    def test_an_empty_line_dismisses_the_whole_card(self, monkeypatch):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "QUESTION_REQUEST",
                "request_id": "ques-1",
                "questions": [
                    {
                        "question": "Which environment?",
                        "header": "Target",
                        "options": [{"label": "staging"}, {"label": "prod"}],
                        "multiSelect": False,
                    },
                    {"question": "Notes?", "options": [], "multiSelect": False},
                ],
                "timeout_seconds": 5,
            },
            {"type": "QUESTION_RESOLVED", "request_id": "ques-1", "decision": "dismissed"},
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("\n")))
        assert posted == [("/api/v1/sessions/s1/questions/ques-1", {"dismissed": True})]

    def test_answers_are_keyed_by_question_text(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "QUESTION_REQUEST",
                "request_id": "ques-1",
                "questions": [
                    {
                        "question": "Which environment?",
                        "options": [{"label": "staging"}, {"label": "prod"}],
                        "multiSelect": False,
                    },
                    {"question": "Anything else?", "options": [], "multiSelect": False},
                ],
                "timeout_seconds": 5,
            },
            {"type": "QUESTION_RESOLVED", "request_id": "ques-1", "decision": "answered"},
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        _send_turn(
            "s1",
            "go",
            live_render=True,
            interactive=True,
            source=_LineSource(stream=io.StringIO("1\nno\n")),
        )
        assert posted == [
            (
                "/api/v1/sessions/s1/questions/ques-1",
                {"answers": {"Which environment?": "staging", "Anything else?": "no"}},
            )
        ]
        out = capsys.readouterr().out
        assert "Which environment?" in out and "1) staging" in out

    def test_two_questions_sharing_identical_text_do_not_stall(self, monkeypatch):
        """Final review Minor 10: `len(collected)` used to stop advancing
        once two questions with the same text collapsed to one dict key, so
        the card re-prompted "answer 2" forever (bounded only by the card's
        own deadline). A dedicated `progress` counter fixes this — both
        answers are still consumed and the card completes after exactly two
        lines."""
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "QUESTION_REQUEST",
                "request_id": "ques-1",
                "questions": [
                    {"question": "Anything else?", "options": [], "multiSelect": False},
                    {"question": "Anything else?", "options": [], "multiSelect": False},
                ],
                "timeout_seconds": 5,
            },
            {"type": "QUESTION_RESOLVED", "request_id": "ques-1", "decision": "answered"},
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        _send_turn(
            "s1",
            "go",
            live_render=True,
            interactive=True,
            source=_LineSource(stream=io.StringIO("first\nsecond\n")),
        )
        # The card completed after exactly two lines (never re-prompted a
        # third time) — the stall this test guards against would have left
        # `posted` empty here (the card times out instead, and this call
        # would hang until the 5s deadline if the reprompt loop consumed
        # every line the fake stream offers).
        assert posted == [("/api/v1/sessions/s1/questions/ques-1", {"answers": {"Anything else?": "second"}})]


class TestUnparsableLineDoesNotFloodOrBlock:
    """Review round 1, finding 1: a line that is not a valid answer to an
    open card must be judged exactly once — never re-read in a spin loop —
    and must remain available for whoever reads next."""

    def test_a_bad_line_is_rejected_once_and_left_in_place(self, monkeypatch, capsys):
        import io
        import time as _time

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "x",
                "reason": "r",
                "timeout_seconds": 3,
            },
            {"type": "APPROVAL_RESOLVED", "request_id": "appr-1", "decision": "allow"},
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        source = _LineSource(stream=io.StringIO("hello there\n"))
        started = _time.monotonic()
        _send_turn("s1", "go", live_render=True, interactive=True, source=source)
        elapsed = _time.monotonic() - started

        assert elapsed < 1, "a rejected line must not be retried in a spin loop against itself"
        out = capsys.readouterr().out
        assert out.count("please type a, s or d") == 1, "one rejection prints the retry prompt exactly once"
        assert posted == [], "the bad line was never a valid decision — nothing should be posted for it"
        # "hello there" was never an answer to this card; it must still be
        # there for whoever reads next (the REPL prompt, or a later card).
        assert source.read(timeout=1) == "hello there"


class TestCardDeterminismUnderAdverseScheduling:
    """Review round 1, finding 2: the card-open drain (see
    `_drain_pending_lines`) must make these two outcomes deterministic by
    construction, not by luck of the default GIL switch interval. Forcing
    `sys.setswitchinterval` far below default and repeating each test many
    times is the reproduction the review used to catch the original flake.
    """

    @pytest.fixture(autouse=True)
    def _adverse_switch_interval(self):
        import sys as _sys

        original = _sys.getswitchinterval()
        _sys.setswitchinterval(1e-6)
        try:
            yield
        finally:
            _sys.setswitchinterval(original)

    def test_typed_allow_is_deterministic(self, monkeypatch):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "rm -rf /work/tmp",
                "reason": "destructive",
                "timeout_seconds": 5,
            },
            {"type": "APPROVAL_RESOLVED", "request_id": "appr-1", "decision": "allow"},
            {"type": "TEXT_MESSAGE_END", "content": "done"},
            {"type": "RUN_FINISHED"},
        ]
        for _ in range(20):
            posted: list[tuple[str, dict]] = []
            monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
            monkeypatch.setattr(
                chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202()
            )
            source = _LineSource(stream=io.StringIO("a\n"))
            # Pin the scenario down to the drain path, not the reader-thread
            # race (final review, Important 4): wait until "a\n" is actually
            # enqueued before the card ever opens, so `_drain_pending_lines`'
            # `peek_nowait` always sees it. Without this, the reader thread
            # and `_send_turn` race under the adverse switch interval above,
            # and the card can open before the line lands — exercising the
            # `_CardOwner` path instead of the drain path this test claims to
            # pin down.
            assert source.wait_for_line(timeout=5.0), "reader thread never enqueued the line"
            result = _send_turn("s1", "go", live_render=True, interactive=True, source=source)
            assert result.error is None
            assert posted == [("/api/v1/sessions/s1/approvals/appr-1", {"decision": "allow"})]

    def test_multi_question_answers_are_deterministic(self, monkeypatch):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "QUESTION_REQUEST",
                "request_id": "ques-1",
                "questions": [
                    {
                        "question": "Which environment?",
                        "options": [{"label": "staging"}, {"label": "prod"}],
                        "multiSelect": False,
                    },
                    {"question": "Anything else?", "options": [], "multiSelect": False},
                ],
                "timeout_seconds": 5,
            },
            {"type": "QUESTION_RESOLVED", "request_id": "ques-1", "decision": "answered"},
            {"type": "RUN_FINISHED"},
        ]
        for _ in range(20):
            posted: list[tuple[str, dict]] = []
            monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
            monkeypatch.setattr(
                chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202()
            )
            source = _LineSource(stream=io.StringIO("1\nno\n"))
            # See the comment in test_typed_allow_is_deterministic above: wait
            # for the first line before the card can open, so the drain path
            # is what runs, deterministically, rather than the owner path.
            assert source.wait_for_line(timeout=5.0), "reader thread never enqueued the line"
            _send_turn(
                "s1",
                "go",
                live_render=True,
                interactive=True,
                source=source,
            )
            assert posted == [
                (
                    "/api/v1/sessions/s1/questions/ques-1",
                    {"answers": {"Which environment?": "staging", "Anything else?": "no"}},
                )
            ]


class TestCardAnswerConfirmation:
    """Review round 1, finding 3: a card answer's HTTP status and
    `{delivered, outcome, reason}` must never be silently treated as
    success."""

    def _events(self):
        return [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "x",
                "reason": "r",
                "timeout_seconds": 5,
            },
            {"type": "RUN_FINISHED"},
        ]

    def test_non_2xx_status_is_rendered_not_swallowed(self, monkeypatch, capsys):
        import io

        import httpx

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(
            chat_mod, "api_post", lambda path, **kw: httpx.Response(403, json={"detail": "chat_access_denied"})
        )

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("a\n")))
        out = capsys.readouterr().out
        assert "answer rejected" in out
        assert "chat_access_denied" in out

    def test_outcome_failed_prints_the_do_not_reanswer_wording(self, monkeypatch, capsys):
        import io

        import httpx

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(
            chat_mod,
            "api_post",
            lambda path, **kw: httpx.Response(
                202, json={"delivered": False, "outcome": "failed", "reason": "unknown_request"}
            ),
        )

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("a\n")))
        out = capsys.readouterr().out
        assert "not confirmed; do not re-answer; waiting for the resolution" in out
        assert "unknown_request" in out

    def test_other_non_ok_outcome_is_still_reported(self, monkeypatch, capsys):
        import io

        import httpx

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(
            chat_mod,
            "api_post",
            lambda path, **kw: httpx.Response(202, json={"delivered": False, "outcome": "no_destination"}),
        )

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("a\n")))
        out = capsys.readouterr().out
        assert "not confirmed" in out
        assert "no_destination" in out

    def test_transport_error_is_reported_not_swallowed(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import AgnesTransportError, _LineSource, _send_turn

        def _raise(path, **kw):
            raise AgnesTransportError("Can't reach the agnes server.")

        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(chat_mod, "api_post", _raise)

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("a\n")))
        out = capsys.readouterr().out
        assert "answer not sent" in out
        assert "Can't reach the agnes server." in out

    def test_a_clean_outcome_prints_no_extra_notice(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._events()))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: _ok202())

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("a\n")))
        out = capsys.readouterr().out
        assert "not confirmed" not in out
        assert "rejected" not in out
        assert "not sent" not in out


class TestLineSourceClose:
    """Review round 1, finding 4: `_LineSource` must implement `close()`
    and the REPL must call it on the way out."""

    def test_read_after_close_returns_eof(self):
        import io

        from cli.commands.chat import _LineSource

        src = _LineSource(stream=io.StringIO(""))
        src.close()
        assert src.read(timeout=1) is None

    def test_close_returns_promptly_even_with_a_reader_parked_on_input(self):
        import time as _time

        from cli.commands.chat import _LineSource

        src = _LineSource(stream=_BlockingStream())
        started = _time.monotonic()
        src.close()
        assert _time.monotonic() - started < 1, "close() must not join a reader thread parked on input"
        assert src.read(timeout=1) is None

    def test_run_interactive_closes_the_shared_line_source_on_exit(self):
        import cli.commands.chat as chat_mod

        closed = []
        original_close = chat_mod._LineSource.close

        def _tracking_close(self):
            closed.append(True)
            return original_close(self)

        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat.api_delete", return_value=_resp(204)),
            patch.object(chat_mod._LineSource, "close", _tracking_close),
        ):
            result = runner.invoke(app, ["chat", "myagent"], input="hello\n/exit\n")

        assert result.exit_code == 0
        assert closed == [True], "the REPL's shared _LineSource must be closed exactly once on exit"

    @pytest.mark.skipif(sys.platform == "win32", reason="pty/termios are POSIX-only")
    def test_close_restores_the_ttys_termios_mode(self):
        """Final re-review NEW-A: `input()` (engaged for Important 5's
        readline fix) puts the tty into raw mode for as long as the reader
        thread is parked inside it — effectively the whole process lifetime,
        since `close()` deliberately never joins the daemon reader thread.
        Without restoring it, the user's shell is left with echo disabled
        after `/exit` ("the new CLI broke my shell").

        GNU readline manipulates the REAL process fd 0/1, not merely
        whatever object `sys.stdin`/`sys.stdout` happen to reference — so
        reassigning those to a pty-backed file object in-process never
        engages raw mode at all. A genuinely separate child PROCESS whose
        fd 0/1/2 truly ARE the pty slave is what reproduces the bug, exactly
        as a real interactive `agnes chat` session's are — spawned via
        `subprocess.Popen` (a fork+exec, safe under pytest's own
        multi-threaded process) rather than `pty.fork()` (a bare `fork()`,
        which deadlocks unpredictably in a multi-threaded parent — observed
        directly under this suite). An out-of-band pair of pipes (never the
        tty itself) gives lockstep synchronization so the parent's
        `termios.tcgetattr` checks land exactly at start, mid-read, and
        post-`close()` — not merely "eventually consistent"."""
        import os
        import pty
        import subprocess
        import termios
        from pathlib import Path

        repo_root = Path(__file__).resolve().parents[1]
        master_fd, slave_fd = pty.openpty()
        to_parent_r, to_parent_w = os.pipe()
        from_parent_r, from_parent_w = os.pipe()

        def _readline_pipe(fd: int) -> bytes:
            buf = b""
            while not buf.endswith(b"\n"):
                chunk = os.read(fd, 1)
                if not chunk:
                    break
                buf += chunk
            return buf

        child_script = (
            "import os, sys, termios, time\n"
            "from cli.commands.chat import _LineSource\n"
            f"to_parent_w, from_parent_r = {to_parent_w}, {from_parent_r}\n"
            "os.write(to_parent_w, b'ready\\n')\n"
            "os.read(from_parent_r, 16)\n"  # wait for "go"
            "src = _LineSource()\n"
            "fd = sys.stdin.fileno()\n"
            "baseline = termios.tcgetattr(fd)\n"
            "deadline = time.monotonic() + 5.0\n"
            "while termios.tcgetattr(fd) == baseline and time.monotonic() < deadline:\n"
            "    time.sleep(0.02)\n"
            "os.write(to_parent_w, b'reading\\n')\n"
            "os.read(from_parent_r, 16)\n"  # wait for "close"
            "src.close()\n"
            "os.write(to_parent_w, b'closed\\n')\n"
        )

        proc = subprocess.Popen(
            [sys.executable, "-c", child_script],
            stdin=slave_fd,
            stdout=slave_fd,
            stderr=slave_fd,
            pass_fds=(to_parent_w, from_parent_r),
            cwd=str(repo_root),
            close_fds=True,
        )
        os.close(slave_fd)
        os.close(to_parent_w)
        os.close(from_parent_r)
        try:
            assert _readline_pipe(to_parent_r) == b"ready\n"
            attrs_before = termios.tcgetattr(master_fd)
            os.write(from_parent_w, b"go\n")

            assert _readline_pipe(to_parent_r) == b"reading\n"
            attrs_while_reading = termios.tcgetattr(master_fd)
            assert attrs_while_reading != attrs_before, (
                "the child never entered input()/raw mode — test setup is not exercising the bug"
            )
            os.write(from_parent_w, b"close\n")

            assert _readline_pipe(to_parent_r) == b"closed\n"
            attrs_after = termios.tcgetattr(master_fd)
        finally:
            proc.wait(timeout=5)
            os.close(master_fd)
            os.close(to_parent_r)
            os.close(from_parent_w)

        assert attrs_after == attrs_before, "close() must restore the tty's termios mode to what it was before"


class TestEmptyQuestionsGuard:
    """Review round 1, finding 6: mirrors the web composer's
    `renderQuestionRequest`, which bails out entirely on an empty
    `questions` list."""

    def test_no_questions_renders_no_card_and_posts_nothing(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        events = [
            {"type": "RUN_STARTED"},
            {"type": "QUESTION_REQUEST", "request_id": "ques-1", "questions": [], "timeout_seconds": 5},
            {"type": "TEXT_MESSAGE_END", "content": "done"},
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append(path) or _ok202())

        result = _send_turn(
            "s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("whatever\n"))
        )
        assert result.error is None
        assert posted == [], "no questions means no card at all — nothing should ever be posted"
        out = capsys.readouterr().out
        assert "needs an answer" not in out


class TestResolutionNotice:
    """Review round 1, finding 8: the resolution notice must surface
    `reason` when present, and must flush any text the trailer gate is
    still holding first."""

    def test_reason_is_appended_when_present(self, monkeypatch, capsys):
        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "x",
                "reason": "r",
                "timeout_seconds": 5,
            },
            {
                "type": "APPROVAL_RESOLVED",
                "request_id": "appr-1",
                "decision": "timeout",
                "reason": "no answer within 5s",
            },
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: _ok202())

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=_BlockingStream()))
        out = capsys.readouterr().out
        assert "card timeout (no answer within 5s)" in out

    def test_held_trailer_text_is_flushed_before_the_notice(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "x",
                "reason": "r",
                "timeout_seconds": 5,
            },
            # A lone backtick could still grow into a ```next_actions
            # opener — the gate holds it rather than printing immediately.
            {"type": "TEXT_MESSAGE_CONTENT", "delta": "`"},
            {"type": "APPROVAL_RESOLVED", "request_id": "appr-1", "decision": "allow"},
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: _ok202())

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("a\n")))
        out = capsys.readouterr().out
        assert "`" in out and "· card allow" in out
        assert out.index("`") < out.index("· card allow"), "held text must be flushed before the resolution notice"


class _FakeStdin:
    """Minimal stdin stand-in for `TestInteractiveWiring`: controls
    `isatty()` independently of what lines it serves, which a plain
    `io.StringIO` cannot (it is never a tty either way)."""

    def __init__(self, isatty_value: bool, lines: list[str]) -> None:
        self._isatty_value = isatty_value
        self._lines = list(lines)

    def isatty(self) -> bool:
        return self._isatty_value

    def readline(self) -> str:
        return self._lines.pop(0) if self._lines else ""


class TestInteractiveWiring:
    """Review round 1, finding 10: `_run_interactive`'s `sys.stdin.isatty()`
    wiring into `_send_turn`'s `interactive` had no direct test."""

    def _run_and_capture(self, isatty_value: bool) -> list[bool]:
        import cli.commands.chat as chat_mod

        captured: list[bool] = []

        def _fake_send_turn(session_id, text, *, live_render, interactive=False, source=None):
            captured.append(interactive)
            return chat_mod.TurnResult(answer="ok")

        with (
            patch.object(chat_mod.sys, "stdin", _FakeStdin(isatty_value, ["hello\n", "/exit\n"])),
            patch.object(chat_mod, "_send_turn", _fake_send_turn),
            patch.object(chat_mod, "_best_effort_delete_session", lambda sid: None),
        ):
            chat_mod._run_interactive("sess-1", "label", owned=True)
        return captured

    def test_isatty_true_reaches_send_turn(self):
        assert self._run_and_capture(True) == [True]

    def test_isatty_false_reaches_send_turn(self):
        assert self._run_and_capture(False) == [False]


class TestOwnerRetiresWithoutLosingALine:
    """Review round 2, new defect A: a line the owner already took must not
    be silently dropped when the card is retired in the same instant — it
    must be reserved for the REPL prompt / a later card's drain, exactly
    like a line the drain itself rejects."""

    def test_a_line_taken_right_before_retirement_is_reserved_not_lost(self):
        """Deterministic reproduction of the reviewer's adversarial-
        scheduling probe (300 trials at `sys.setswitchinterval(1e-6)`,
        298/300 lost): rather than relying on timing luck, the fake source
        itself sets `stop` between handing the owner a line and the
        owner's own retirement check, which is exactly the interleaving
        the probe was hunting for."""
        import threading

        from cli.commands.chat import _CardOwner

        reserved: list[str] = []

        class _RaceSource:
            def __init__(self):
                self._owner: _CardOwner | None = None
                self._owner_ready = threading.Event()

            def set_owner(self, owner: _CardOwner) -> None:
                self._owner = owner
                self._owner_ready.set()

            def read_for_owner(self, timeout=None):
                self._owner_ready.wait()
                assert self._owner is not None
                # The exact race: a resolution/terminal event retires the
                # card in the same instant this line is handed over.
                self._owner.stop.set()
                return "next command"

            def reserve_for_others(self, line: str) -> None:
                reserved.append(line)

        source = _RaceSource()
        owner = _CardOwner(
            deadline_s=5.0,
            source=source,
            answer=lambda line: pytest.fail(f"must not be called: {line!r} was already retired"),
        )
        source.set_owner(owner)
        # NOT `owner.close()`: that would set `stop` itself and could beat
        # the owner thread to its own grace-period check, retiring it
        # before `read_for_owner` (and the race it stages) ever runs. The
        # fake source is what sets `stop` here — just wait for the thread
        # it drives to actually finish.
        owner._thread.join(timeout=2)
        assert not owner._thread.is_alive(), "the owner thread did not finish"

        assert reserved == ["next command"], "a line taken right before retirement must be reserved, not dropped"


class TestOverlappingCards:
    """Devin review, "Overlapping cards lose REPL ownership": a second card
    closed the first card's owner and left the first pending with no way to
    answer it from this REPL. Cards are still served one at a time (one stdin
    reader), but the superseded card is now declined explicitly."""

    @staticmethod
    def _two_approval_cards():
        return [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "one",
                "timeout_seconds": 30,
            },
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-2",
                "tool": "Bash",
                "command": "two",
                "timeout_seconds": 30,
            },
            {"type": "RUN_FINISHED"},
        ]

    def test_a_superseded_approval_card_is_denied_explicitly(self, monkeypatch, capsys):
        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted: list[tuple[str, dict]] = []
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(self._two_approval_cards()))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        # Nothing is ever typed: the only thing that can retire the first
        # card from this REPL is the supersede path.
        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=_BlockingStream()))

        assert ("/api/v1/sessions/s1/approvals/appr-1", {"decision": "deny"}) in posted, (
            "the superseded card was left pending instead of being declined"
        )
        assert "declined" in capsys.readouterr().out

    def test_a_superseded_question_card_is_dismissed_explicitly(self, monkeypatch, capsys):
        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "QUESTION_REQUEST",
                "request_id": "ques-1",
                "questions": [{"question": "Which environment?", "options": [{"label": "staging"}]}],
                "timeout_seconds": 30,
            },
            {
                "type": "QUESTION_REQUEST",
                "request_id": "ques-2",
                "questions": [{"question": "Which region?", "options": [{"label": "eu"}]}],
                "timeout_seconds": 30,
            },
            {"type": "RUN_FINISHED"},
        ]
        posted: list[tuple[str, dict]] = []
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=_BlockingStream()))

        assert ("/api/v1/sessions/s1/questions/ques-1", {"dismissed": True}) in posted

    def test_a_slow_answer_still_in_flight_is_never_also_declined(self, monkeypatch, capsys):
        """Devin review, "Slow answers race automatic denials": the card POST's
        timeout is httpx's per-operation budget, not a wall clock, so a
        trickling response can outlive `_CardOwner.close()`'s join. The owner
        then looks unanswered and the superseding card used to post a `deny`
        while the user's `allow` was still on the wire — two decisions for one
        card, and whichever reached the gate first won.

        Gated fake: the first POST blocks inside the request until the test
        releases it, which is exactly the "answer outlived close()" state, and
        the second card is emitted while it is still blocked."""
        import threading

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted: list[tuple[str, dict]] = []
        in_post = threading.Event()
        release = threading.Event()
        typed = threading.Event()

        class _TypedAfterTheCard:
            """Hands over the user's `a` only once the card is open, so the
            card-open drain finds nothing and a real `_CardOwner` thread is
            the one that answers — the configuration this race needs."""

            def __init__(self):
                self._sent = False

            def readline(self):
                if self._sent:
                    threading.Event().wait()  # nothing more is ever typed
                assert typed.wait(5), "the card never opened"
                self._sent = True
                return "a\n"

        def gated_post(path, **kw):
            first_for_the_card = path.endswith("/appr-1") and not in_post.is_set()
            posted.append((path, kw.get("json")))
            if first_for_the_card:
                # Only the user's own answer is gated; a SECOND decision for
                # the same card (the bug) returns at once, so this test fails
                # on its assertion rather than on a deadlock.
                in_post.set()
                assert release.wait(5), "the gated answer was never released"
            return _ok202()

        def _events():
            yield {"type": "RUN_STARTED"}
            yield {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "one",
                "timeout_seconds": 30,
            }
            # Resuming here means the card is rendered and its owner thread
            # started: only now does the user "type".
            typed.set()
            # Synchronised on the answer being INSIDE its POST, not on a
            # sleep: this is the exact window the finding describes.
            assert in_post.wait(5), "the owner never started posting its answer"
            yield {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-2",
                "tool": "Bash",
                "command": "two",
                "timeout_seconds": 30,
            }
            release.set()
            yield {"type": "RUN_FINISHED"}

        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: _events())
        monkeypatch.setattr(chat_mod, "api_post", gated_post)
        # The join must expire while the answer is still in flight — the
        # condition that used to leave `answered` unset.
        monkeypatch.setattr(chat_mod, "_CARD_CLOSE_JOIN_TIMEOUT_S", 0.05)

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=_TypedAfterTheCard()))

        for_first = [entry for entry in posted if entry[0].endswith("/appr-1")]
        assert for_first == [("/api/v1/sessions/s1/approvals/appr-1", {"decision": "allow"})], (
            "a decision was sent twice for one card: the supersede raced the in-flight answer"
        )
        assert "already answered" in capsys.readouterr().out

    def test_a_card_already_answered_is_not_declined_again(self, monkeypatch, capsys):
        """The first card IS answered (an `a` is typed for it); a later card
        must not then post a second, contradicting decision for it."""
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted: list[tuple[str, dict]] = []

        source = _LineSource(stream=io.StringIO("a\n"))

        def _events():
            yield {"type": "RUN_STARTED"}
            yield {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "one",
                "timeout_seconds": 30,
            }
            # Synchronise on the answer actually being posted rather than on
            # a sleep: the second card is only emitted once the first one's
            # decision is on the wire.
            deadline = time.monotonic() + 5
            while not posted and time.monotonic() < deadline:
                time.sleep(0.005)
            yield {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-2",
                "tool": "Bash",
                "command": "two",
                "timeout_seconds": 30,
            }
            yield {"type": "RUN_FINISHED"}

        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: _events())
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        _send_turn("s1", "go", live_render=True, interactive=True, source=source)

        for_first = [entry for entry in posted if entry[0].endswith("/appr-1")]
        assert for_first == [("/api/v1/sessions/s1/approvals/appr-1", {"decision": "allow"})], (
            "an already-answered card must not be declined a second time"
        )


class TestReservationsAreFifo:
    """Devin review, "Card cleanup erases queued input": a reservation must
    never overwrite one already in hand — the two reservation paths (a
    card-open drain rejecting a pre-card line, and a `_CardOwner` giving back
    a line it never interpreted) can both fire inside one card-resolution
    race, and the single slot silently dropped the older line."""

    def test_a_second_reservation_does_not_drop_the_first(self):
        import io

        from cli.commands.chat import _LineSource

        src = _LineSource(stream=io.StringIO("next command\nanswer-ish\n"))
        # The card-open drain rejects the line typed before the card and
        # reserves it (exactly what `_drain_pending_lines` does).
        assert src.wait_for_line(timeout=2)
        assert src.peek_nowait() == (True, "next command")
        src.reserve_for_others(src.take_nowait())

        # The owner reads the NEXT line — never the reserved one — and is
        # retired before it can interpret it, so it hands it back.
        owner_line = src.read_for_owner(timeout=2)
        assert owner_line == "answer-ish", "the owner must not see the reserved pre-card line"
        src.reserve_for_others(owner_line)

        # Both survive, in the order they were typed.
        assert src.read(timeout=1) == "next command"
        assert src.read(timeout=1) == "answer-ish"

    def test_a_reservation_wakes_a_prompt_already_waiting(self):
        """A retiring owner can hand a line back while the REPL prompt is
        already parked in `read()`; the prompt must get it then, not on the
        user's next keystroke."""
        import threading

        from cli.commands.chat import _LineSource

        src = _LineSource(stream=_BlockingStream())
        parked = threading.Event()
        got: list[str | None] = []

        def _prompt():
            parked.set()
            got.append(src.read(timeout=5))

        t = threading.Thread(target=_prompt, daemon=True)
        t.start()
        parked.wait(timeout=2)
        src.reserve_for_others("handed back")
        t.join(timeout=5)
        assert not t.is_alive(), "the parked read never returned"
        assert got == ["handed back"]


class TestReservedLineSurvivesEOF:
    """Review round 2, new defect B: `read()` must serve a reserved line
    even after `_eof` becomes true via a DIFFERENT read path, and stdin
    already at EOF before a card opens must not look like an ordinary
    silent decision."""

    def test_read_serves_a_reserved_line_even_after_eof_elsewhere(self):
        import io

        from cli.commands.chat import _LineSource

        src = _LineSource(stream=io.StringIO(""))
        # `read_for_owner` observes the real stdin EOF first, setting the
        # sticky `_eof` flag — simulating the owner consuming the EOF
        # sentinel while a rejected line sits in reserve.
        assert src.read_for_owner(timeout=1) is None
        src.reserve_for_others("next command")

        assert src.read(timeout=1) == "next command", "a reserved line must survive an unrelated EOF"
        assert src.read(timeout=1) is None, "once the reservation is served, EOF resumes as normal"

    def test_pre_card_eof_is_denied_with_a_printed_note(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "x",
                "reason": "r",
                "timeout_seconds": 5,
            },
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        # stdin is already at EOF before the card even opens.
        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("")))

        assert posted == [("/api/v1/sessions/s1/approvals/appr-1", {"decision": "deny"})]
        out = capsys.readouterr().out
        assert "stdin is already closed" in out

    def test_pre_card_eof_dismisses_a_question_with_a_printed_note(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        posted = []
        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "QUESTION_REQUEST",
                "request_id": "ques-1",
                "questions": [{"question": "Which environment?", "options": [], "multiSelect": False}],
                "timeout_seconds": 5,
            },
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: posted.append((path, kw.get("json"))) or _ok202())

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("")))

        assert posted == [("/api/v1/sessions/s1/questions/ques-1", {"dismissed": True})]
        out = capsys.readouterr().out
        assert "stdin is already closed" in out


class TestQuestionAnswerDeduplicationAndHint:
    """Review round 2, minor 6: duplicate picks must not produce a
    duplicate label (the web's `Set` cannot either), and the prompt must
    say a mixed option+free-text line is taken as free text."""

    QUESTION = {
        "question": "Which environment?",
        "options": [{"label": "staging"}, {"label": "prod"}, {"label": "dev"}],
        "multiSelect": True,
    }

    def test_a_repeated_pick_is_deduplicated(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "1,1") == "staging"

    def test_repeated_and_distinct_picks_keep_first_occurrence_order(self):
        from cli.commands.chat import _question_answer_from_line

        assert _question_answer_from_line(self.QUESTION, "1,2,1,3,2") == "staging, prod, dev"

    def test_single_select_dedup_is_moot_but_harmless(self):
        from cli.commands.chat import _question_answer_from_line

        single = {**self.QUESTION, "multiSelect": False}
        assert _question_answer_from_line(single, "1,1") == "staging"

    def test_prompt_hints_a_mixed_line_is_free_text(self, monkeypatch, capsys):
        import io

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        events = [
            {"type": "RUN_STARTED"},
            {
                "type": "QUESTION_REQUEST",
                "request_id": "ques-1",
                "questions": [
                    {"question": "Which?", "options": [{"label": "staging"}, {"label": "prod"}], "multiSelect": True},
                    {"question": "Env?", "options": [{"label": "a"}, {"label": "b"}], "multiSelect": False},
                ],
                "timeout_seconds": 5,
            },
            {"type": "RUN_FINISHED"},
        ]
        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: iter(events))
        monkeypatch.setattr(chat_mod, "api_post", lambda path, **kw: _ok202())

        _send_turn("s1", "go", live_render=True, interactive=True, source=_LineSource(stream=io.StringIO("1\n1\n")))
        out = capsys.readouterr().out
        assert "taken as free text" in out


class TestOwnerAnswerFailureIsReported:
    """Review round 2, residual: `_CardOwner._run`'s blind `except
    Exception` used to return silently — a broken `answer` callback must
    print something instead of vanishing until the server's own timeout."""

    def test_an_unexpected_exception_from_answer_is_printed(self, monkeypatch, capsys):
        import time as _time

        import cli.commands.chat as chat_mod
        from cli.commands.chat import _LineSource, _send_turn

        class _DelayedStream:
            """Serves its one line only after `delay` — long enough that
            the synchronous card-open drain (which runs first, and fast)
            sees nothing queued, so this line reaches the `_CardOwner`
            instead, not `_drain_pending_lines`."""

            def __init__(self, line: str, delay: float) -> None:
                self._line = line
                self._delay = delay
                self._served = False

            def readline(self) -> str:
                if self._served:
                    return ""
                self._served = True
                _time.sleep(self._delay)
                return self._line

        def _events():
            yield {"type": "RUN_STARTED"}
            yield {
                "type": "APPROVAL_REQUEST",
                "request_id": "appr-1",
                "tool": "Bash",
                "command": "x",
                "reason": "r",
                "timeout_seconds": 5,
            }
            # Real SSE timing, unlike a plain list: gives the owner (grace
            # period + the delayed stream below) time to actually read the
            # line and fail before the stream's own RUN_FINISHED retires it
            # first.
            _time.sleep(0.5)
            yield {"type": "RUN_FINISHED"}

        monkeypatch.setattr(chat_mod, "_iter_turn_events", lambda *a, **k: _events())

        def _boom(path, **kw):
            raise RuntimeError("boom")

        monkeypatch.setattr(chat_mod, "api_post", _boom)

        source = _LineSource(stream=_DelayedStream("a\n", delay=0.2))
        _send_turn("s1", "go", live_render=True, interactive=True, source=source)

        out = capsys.readouterr().out
        assert "answer failed" in out
        assert "boom" in out


# ---------------------------------------------------------------------------
# `agnes chat upload` reaches everything the product says it accepts (#2592)
# ---------------------------------------------------------------------------


class TestUploadContentTypeParity:
    """Every accepted extension must survive the CLI's own type guess.

    ``_guess_content_type`` maps a handful of suffixes and falls back to
    ``application/octet-stream`` — so ``.rtf`` and ``.pptx``, which the
    endpoint has accepted since #2492/#2505, were being refused from the CLI
    and the MCP tool for the same reason the browser was: a content type
    nobody could identify was taken as evidence against the file. The server
    now reads the extension when the type says nothing, which is what makes
    this a parity guard rather than a second allowlist to maintain.
    """

    def test_every_accepted_extension_uploads_from_the_cli(self) -> None:
        from src.chat_upload_types import accepted_extensions, is_accepted

        for kind in ("data", "image", "document"):
            for ext in accepted_extensions(kind):
                if "/" in ext:  # an unlabelled type, not an extension
                    continue
                name = f"sample.{ext}"
                guessed = chat_mod._guess_content_type(Path(name))
                assert is_accepted(kind, guessed, name), (
                    f"`agnes chat upload {name} --kind {kind}` would be refused: the CLI guesses {guessed!r}"
                )
