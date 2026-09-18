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
import re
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)) as mock_delete,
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent", "--once", "hi"])

        assert "partial answer so far" in result.output
        assert "no agent activity" in result.output
        assert result.exit_code != 0

    def test_run_error_event_exits_nonzero_with_rendered_message(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_ERROR)),
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)) as mock_delete,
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent"], input="hi\n/exit\n")

        assert result.exit_code == 0
        assert "echo: hi" in result.output
        assert "(no answer)" not in result.output

    def test_interactive_prints_the_answer_when_only_blank_deltas_streamed(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_BLANK_DELTAS_ONLY)),
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "myagent"], input="hi\n/exit\n")

        assert result.exit_code == 0
        assert "echo: hi" in result.output
        assert "(no answer)" not in result.output

    def test_eof_also_quits_and_cleans_up(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)) as mock_delete,
        ):
            # No trailing /exit — the input just runs out (EOF).
            result = runner.invoke(app, ["chat", "myagent"], input="hello\n")

        assert result.exit_code == 0
        assert mock_delete.called

    def test_blank_lines_and_empty_input_are_skipped(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})),
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)) as mock_sse,
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)) as mock_delete,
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)) as mock_delete,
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)) as mock_delete,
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
        ):
            result = runner.invoke(app, ["chat", "--agent", "skills", "--once", "hi"])

        assert result.exit_code == 0
        assert mock_post.call_args_list[0].args[0] == "/api/v1/agents/skills/sessions"

    def test_agent_flag_equals_form_also_works(self):
        with (
            patch("cli.commands.chat.api_post", return_value=_resp(201, {"session_id": "sess-1"})) as mock_post,
            patch("cli.commands.chat.api_post_sse", return_value=iter(EVENTS_HI)),
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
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
            patch("cli.commands.chat._sandbox_api_delete", return_value=_resp(204)),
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
    """`agnes chat sessions` as a SERVER-paged listing (#2529).

    This class arrived with #2486, when `GET /api/chat/sessions` took no
    `limit`/`cursor` and the command sliced the full response locally,
    disclosing the cut. That was written as an explicit interim, waiting on
    exactly the route #2529 shipped — so the interim is gone: the cut is made
    by the server, `--cursor` walks the pages, and there is no "showing N of
    M" because the command no longer sees an M it is hiding part of.

    What survives from #2486, because it was never about the slice: the
    `source: server` origin trailer on every human run, the server-only
    `--scope` exemption stated in the help, and the empty state that hints
    the next step instead of stopping at the fact.
    """

    def test_json_prints_server_rows_verbatim(self):
        with patch("cli.commands.chat.api_get_json", return_value=SESSION_ROWS) as g:
            result = runner.invoke(app, ["chat", "sessions", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.output) == SESSION_ROWS
        assert g.call_args.args[0] == "/api/chat/sessions"

    def test_limit_is_forwarded_to_the_server_not_sliced_locally(self):
        """The interim's replacement: `--limit` is the SERVER's page size.

        The rows the command prints are exactly the rows it was handed — it
        never receives the rest and so never hides any, which is why no
        "showing N of M" disclosure is owed (nor possible).
        """
        envelope = {"sessions": SESSION_ROWS[:2], "next_cursor": None}
        with patch("cli.commands.chat.api_get_json", return_value=envelope) as g:
            result = runner.invoke(app, ["chat", "sessions", "--limit", "2"])
        assert result.exit_code == 0
        _, kwargs = g.call_args
        assert kwargs == {"limit": 2}
        out = _clean(result.stdout)
        assert "showing" not in out

    def test_a_next_cursor_prints_the_command_that_continues(self):
        envelope = {"sessions": SESSION_ROWS[:2], "next_cursor": "abc"}
        with patch("cli.commands.chat.api_get_json", return_value=envelope):
            result = runner.invoke(app, ["chat", "sessions", "--limit", "2"])
        assert "--cursor abc" in _clean(result.output)

    def test_human_output_lists_rows_and_ends_with_the_source_trailer(self):
        with patch("cli.commands.chat.api_get_json", return_value=SESSION_ROWS):
            result = runner.invoke(app, ["chat", "sessions"])
        out = _clean(result.output)
        assert "s-web" in out and "Pinned one" in out
        assert out.rstrip().endswith("source: server")

    def test_help_documents_the_server_only_scope_exemption(self):
        """Devin review: a read command without `--scope` must document the
        exemption (command-UX playbook, "Server-only reads") rather than
        grow a scope flag whose `local` value could never work."""
        result = runner.invoke(app, ["chat", "sessions", "--help"])
        out = _clean(result.stdout)
        assert "Server-only" in out and "agnes pull" in out
        assert runner.invoke(app, ["chat", "sessions", "--scope", "server"]).exit_code != 0

    def test_help_no_longer_claims_an_interim_local_slice(self):
        """The inverse of #2486's `test_help_states_the_interim_local_slice`.

        That note promised a switch to server-side paging "once the server
        offers it". It does now, so the note would be a false statement about
        the command's own scope — the exact failure the command-UX rule it was
        written to satisfy is about.
        """
        out = _clean(runner.invoke(app, ["chat", "sessions", "--help"]).stdout)
        assert "Interim" not in out

    def test_empty_hints_next_step(self):
        with patch("cli.commands.chat.api_get_json", return_value=[]):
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


# ---------------------------------------------------------------------------
# `agnes chat sessions ...` / `agnes chat transcript` (spec §5.3)
# ---------------------------------------------------------------------------

_ROW = {
    "id": "c1",
    "title": "Q3 revenue",
    "pinned": False,
    "archived": False,
    "message_count": 4,
    "agent_id": None,
    "agent_label": "Default agent",
    "last_message_at": "2026-09-15T10:00:00+00:00",
}


class TestSessionsListing:
    def test_bare_json_keeps_the_legacy_array_shape(self):
        with patch("cli.commands.chat.api_get_json", return_value=[_ROW]) as mock_get:
            result = runner.invoke(app, ["chat", "sessions", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout) == [_ROW]
        # No new flag was passed, so no query params opt into paging.
        _, kwargs = mock_get.call_args
        assert kwargs == {}

    def test_limit_opts_into_the_paged_envelope(self):
        envelope = {"sessions": [_ROW], "next_cursor": None}
        with patch("cli.commands.chat.api_get_json", return_value=envelope) as mock_get:
            result = runner.invoke(app, ["chat", "sessions", "--limit", "10", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout)["sessions"][0]["id"] == "c1"
        _, kwargs = mock_get.call_args
        assert kwargs == {"limit": 10}

    def test_archived_and_all_and_cursor_are_all_forwarded(self):
        envelope = {"sessions": [], "next_cursor": None}
        with patch("cli.commands.chat.api_get_json", return_value=envelope) as mock_get:
            runner.invoke(app, ["chat", "sessions", "--archived", "--all", "--cursor", "abc", "--json"])
        _, kwargs = mock_get.call_args
        assert kwargs == {"archived": True, "all": True, "cursor": "abc"}

    def test_human_output_renders_a_table(self):
        with patch("cli.commands.chat.api_get_json", return_value=[_ROW]):
            result = runner.invoke(app, ["chat", "sessions"])
        assert result.exit_code == 0
        assert "Q3 revenue" in result.stdout
        assert "Default agent" in result.stdout

    def test_not_found_style_error_renders_under_json(self):
        from cli.v2_client import V2ClientError

        def _boom(path, **params):
            raise V2ClientError(status_code=404, body={})

        with patch("cli.commands.chat.api_get_json", side_effect=_boom):
            result = runner.invoke(app, ["chat", "sessions", "--limit", "1", "--json"])
        assert result.exit_code == 1
        body = json.loads(result.stdout)
        assert body["error"] == "not_found"
        assert "agnes chat sessions" in body["message"]

    def test_limit_over_the_ceiling_renders_the_typed_error_not_a_python_repr(self):
        """task-13 final-review I-3: before the server route was fixed to
        answer the shared typed `400 invalid_query`, a bare FastAPI `le=`
        422 carried a LIST-shaped `detail`
        (`cli.commands.chat._unwrap_chat_error` sees a `list`, not a dict,
        and falls through every branch to `("request_failed", str(exc),
        None)`) — printing a Python repr of the validation-error list with
        the actual ceiling nowhere in it. This pins the FIXED shape: the
        server now answers the same `{"error": "invalid_query", "message":
        "limit must be between 1 and 200"}` `agnes library list` already
        renders cleanly."""
        from cli.v2_client import V2ClientError

        def _boom(path, **params):
            raise V2ClientError(
                status_code=400,
                body={"detail": {"error": "invalid_query", "message": "limit must be between 1 and 200"}},
            )

        with patch("cli.commands.chat.api_get_json", side_effect=_boom):
            result = runner.invoke(app, ["chat", "sessions", "--limit", "500", "--json"])
        assert result.exit_code == 1
        body = json.loads(result.stdout)
        assert body["error"] == "invalid_query"
        assert body["message"] == "limit must be between 1 and 200"

        with patch("cli.commands.chat.api_get_json", side_effect=_boom):
            result = runner.invoke(app, ["chat", "sessions", "--limit", "500"])
        assert result.exit_code == 1
        assert "limit must be between 1 and 200" in result.stdout + result.stderr
        assert "ValidationError" not in result.stdout + result.stderr


class TestSessionsMutations:
    def test_pin_returns_the_updated_row(self):
        with patch("cli.commands.chat.api_put_json", return_value={**_ROW, "pinned": True}) as mock_put:
            result = runner.invoke(app, ["chat", "sessions", "pin", "c1", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout)["pinned"] is True
        args, _ = mock_put.call_args
        assert args == ("/api/chat/sessions/c1/pin", {"pinned": True})

    def test_unpin_sends_pinned_false(self):
        with patch("cli.commands.chat.api_put_json", return_value={**_ROW, "pinned": False}) as mock_put:
            runner.invoke(app, ["chat", "sessions", "unpin", "c1", "--json"])
        args, _ = mock_put.call_args
        assert args == ("/api/chat/sessions/c1/pin", {"pinned": False})

    def test_rename_sends_the_new_title(self):
        with patch("cli.commands.chat.api_put_json", return_value={**_ROW, "title": "New title"}) as mock_put:
            result = runner.invoke(app, ["chat", "sessions", "rename", "c1", "New title", "--json"])
        assert result.exit_code == 0
        args, _ = mock_put.call_args
        assert args == ("/api/chat/sessions/c1/title", {"title": "New title"})
        assert json.loads(result.stdout)["title"] == "New title"

    def test_archive_and_unarchive_hit_the_archived_route(self):
        with patch("cli.commands.chat.api_put_json", return_value={**_ROW, "archived": True}) as mock_put:
            runner.invoke(app, ["chat", "sessions", "archive", "c1", "--json"])
        assert mock_put.call_args.args == ("/api/chat/sessions/c1/archived", {"archived": True})

        with patch("cli.commands.chat.api_put_json", return_value={**_ROW, "archived": False}) as mock_put:
            runner.invoke(app, ["chat", "sessions", "unarchive", "c1", "--json"])
        assert mock_put.call_args.args == ("/api/chat/sessions/c1/archived", {"archived": False})

    def test_mutation_typed_error_renders_human_message(self):
        from cli.v2_client import V2ClientError

        def _boom(path, payload):
            raise V2ClientError(
                status_code=409, body={"detail": {"error": "session_archived", "message": "It is archived."}}
            )

        with patch("cli.commands.chat.api_put_json", side_effect=_boom):
            result = runner.invoke(app, ["chat", "sessions", "pin", "c1"])
        assert result.exit_code == 1
        assert "It is archived." in result.output


class TestSessionsDelete:
    def test_soft_delete_hits_the_plain_route(self):
        with patch("cli.commands.chat.api_delete", return_value={}) as mock_delete:
            result = runner.invoke(app, ["chat", "sessions", "delete", "c1", "--json"])
        assert result.exit_code == 0
        assert mock_delete.call_args.args == ("/api/chat/sessions/c1",)

    def test_permanent_delete_refuses_a_live_conversation(self):
        """spec §5.3: --permanent is only for an already-archived conversation."""
        with (
            patch("cli.commands.chat.api_get_json", return_value={"sessions": [_ROW], "next_cursor": None}),
            patch("cli.commands.chat.api_delete") as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "sessions", "delete", "c1", "--permanent", "--json"])
        assert result.exit_code == 1
        assert mock_delete.call_count == 0
        body = json.loads(result.stdout)
        assert body["error"] == "not_archived"

    def test_permanent_delete_requires_confirmation_outside_json(self):
        archived_row = {**_ROW, "archived": True}
        with (
            patch("cli.commands.chat.api_get_json", return_value={"sessions": [archived_row], "next_cursor": None}),
            patch("cli.commands.chat.api_delete", return_value={}) as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "sessions", "delete", "c1", "--permanent"], input="n\n")
        assert mock_delete.call_count == 0, "a declined confirmation must not delete"
        assert result.exit_code != 0

    def test_permanent_delete_skips_the_prompt_under_json(self):
        archived_row = {**_ROW, "archived": True}
        with (
            patch("cli.commands.chat.api_get_json", return_value={"sessions": [archived_row], "next_cursor": None}),
            patch("cli.commands.chat.api_delete", return_value={}) as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "sessions", "delete", "c1", "--permanent", "--json"])
        assert result.exit_code == 0
        assert mock_delete.call_args.args == ("/api/chat/sessions/c1/permanent",)

    def test_permanent_delete_with_yes_skips_the_prompt(self):
        archived_row = {**_ROW, "archived": True}
        with (
            patch("cli.commands.chat.api_get_json", return_value={"sessions": [archived_row], "next_cursor": None}),
            patch("cli.commands.chat.api_delete", return_value={}) as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "sessions", "delete", "c1", "--permanent", "--yes"])
        assert result.exit_code == 0
        assert mock_delete.call_count == 1

    def test_permanent_delete_asks_the_server_to_enforce_archived_only(self):
        """Devin #2529: the CLI precheck is a TOCTOU window — a conversation
        unarchived between the listing and the DELETE would still be erased.
        The request must carry `require_archived=true` so the SERVER refuses
        on the state it sees at delete time."""
        archived_row = {**_ROW, "archived": True}
        with (
            patch("cli.commands.chat.api_get_json", return_value={"sessions": [archived_row], "next_cursor": None}),
            patch("cli.commands.chat.api_delete", return_value={}) as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "sessions", "delete", "c1", "--permanent", "--json"])
        assert result.exit_code == 0
        assert mock_delete.call_args.kwargs == {"require_archived": "true"}

    def test_soft_delete_sends_no_precondition(self):
        with patch("cli.commands.chat.api_delete", return_value={}) as mock_delete:
            result = runner.invoke(app, ["chat", "sessions", "delete", "c1", "--json"])
        assert result.exit_code == 0
        assert mock_delete.call_args.args == ("/api/chat/sessions/c1",)
        assert mock_delete.call_args.kwargs == {}

    def test_permanent_delete_renders_the_servers_not_archived_refusal(self):
        """The race the precheck cannot see: the row listed as archived, the
        server refuses because it was restored in between. The CLI must
        render the server's typed answer, not its own optimistic success."""
        archived_row = {**_ROW, "archived": True}
        from cli.v2_client import V2ClientError

        refusal = V2ClientError(
            status_code=409,
            body={"detail": {"error": "not_archived", "message": "Archive this conversation first."}},
        )
        with (
            patch("cli.commands.chat.api_get_json", return_value={"sessions": [archived_row], "next_cursor": None}),
            patch("cli.commands.chat.api_delete", side_effect=refusal),
        ):
            result = runner.invoke(app, ["chat", "sessions", "delete", "c1", "--permanent", "--json"])
        assert result.exit_code == 1
        assert json.loads(result.stdout)["error"] == "not_archived"

    def test_permanent_delete_unknown_id_is_not_found(self):
        with (
            patch("cli.commands.chat.api_get_json", return_value={"sessions": [], "next_cursor": None}),
            patch("cli.commands.chat.api_delete") as mock_delete,
        ):
            result = runner.invoke(app, ["chat", "sessions", "delete", "nope", "--permanent", "--json"])
        assert result.exit_code == 1
        assert mock_delete.call_count == 0
        assert json.loads(result.stdout)["error"] == "not_found"


def test_sessions_continuation_repeats_the_flags_that_shaped_the_page():
    """Devin #2529 round 3: `agnes chat sessions --archived --cursor <x>`
    printed as a bare `--cursor` applied page two's offset to the DEFAULT
    (live-only) list — a different result set."""
    body = {"sessions": [_ROW], "next_cursor": "o:5"}
    with patch("cli.commands.chat.api_get_json", return_value=body):
        result = runner.invoke(app, ["chat", "sessions", "--archived", "--limit", "5"])
    assert result.exit_code == 0
    line = next(ln for ln in result.output.splitlines() if ln.startswith("More:"))
    assert "--archived" in line and "--limit 5" in line and "--cursor o:5" in line

    with patch("cli.commands.chat.api_get_json", return_value=body):
        result = runner.invoke(app, ["chat", "sessions", "--all"])
    line = next(ln for ln in result.output.splitlines() if ln.startswith("More:"))
    assert "--all" in line and "--cursor o:5" in line


def test_sessions_help_says_it_is_server_only():
    """Conversations are server app-state, never pulled locally, so this
    read has no `--scope` — the command-UX playbook's one sanctioned
    exemption, which must be stated in the help text."""
    result = runner.invoke(app, ["chat", "sessions", "--help"])
    assert result.exit_code == 0
    assert "server-only" in result.output.lower()


class TestFindSessionRow:
    """task-13 brief parked item (task 5): `_find_session_row` pages the
    FULL `all=true` listing to exhaustion rather than stopping at one page
    (task-5-review Important 3) — a row past page 1 must still be found."""

    def test_exhaustive_paging_finds_a_row_past_page_one(self):
        pages = [
            {"sessions": [{"id": "c1"}], "next_cursor": "p2"},
            {"sessions": [{"id": "c2", "title": "found me"}], "next_cursor": None},
        ]
        calls = []

        def _fake(path, **params):
            calls.append(params)
            return pages.pop(0)

        with patch("cli.commands.chat.api_get_json", side_effect=_fake):
            row = chat_mod._find_session_row("c2")
        assert row == {"id": "c2", "title": "found me"}
        assert calls[0] == {"all": True, "limit": chat_mod._SESSION_LOOKUP_PAGE_SIZE}
        assert calls[1] == {"all": True, "limit": chat_mod._SESSION_LOOKUP_PAGE_SIZE, "cursor": "p2"}

    def test_exhaustive_paging_returns_none_when_never_found(self):
        pages = [
            {"sessions": [{"id": "c1"}], "next_cursor": "p2"},
            {"sessions": [{"id": "c3"}], "next_cursor": None},
        ]
        with patch("cli.commands.chat.api_get_json", side_effect=lambda path, **params: pages.pop(0)):
            row = chat_mod._find_session_row("nope")
        assert row is None

    def test_bare_array_response_is_tolerated(self):
        """An older server that predates paging answers the bare,
        already-complete array — `_paged_rows` must take that as the whole
        (single-page) listing rather than reading the missing `next_cursor`
        as "keep paging forever"."""
        with patch(
            "cli.commands.chat.api_get_json",
            return_value=[{"id": "c1"}, {"id": "c2", "title": "found me"}],
        ):
            row = chat_mod._find_session_row("c2")
        assert row == {"id": "c2", "title": "found me"}


class TestSessionsFiles:
    def test_bare_files_lists(self):
        body = {"files": [{"path": "outputs/report.csv", "size_bytes": 1234}], "truncated": False}
        with patch("cli.commands.chat.api_get_json", return_value=body) as mock_get:
            result = runner.invoke(app, ["chat", "sessions", "files", "c1", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout) == body
        assert mock_get.call_args.args == ("/api/chat/sessions/c1/files",)

    def test_files_human_output_lists_paths(self):
        body = {"files": [{"path": "outputs/report.csv", "size_bytes": 1234}], "truncated": False}
        with patch("cli.commands.chat.api_get_json", return_value=body):
            result = runner.invoke(app, ["chat", "sessions", "files", "c1"])
        assert "outputs/report.csv" in result.stdout
        assert "truncated" not in result.output

    def test_files_human_output_notes_a_truncated_listing(self):
        """task-5-review Minor 9: `SessionFilesResponse.truncated` was read
        server-side but dropped on the way to the human view — a truncated
        drawer listing looked complete."""
        body = {"files": [{"path": "outputs/report.csv", "size_bytes": 1234}], "truncated": True}
        with patch("cli.commands.chat.api_get_json", return_value=body):
            result = runner.invoke(app, ["chat", "sessions", "files", "c1"])
        assert "truncated" in result.output.lower()

    def test_download_streams_to_the_files_own_name_by_default(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        with patch("cli.commands.chat.api_get_stream", autospec=True, return_value=42) as mock_stream:
            result = runner.invoke(app, ["chat", "sessions", "files", "download", "c1", "outputs/report.csv", "--json"])
        assert result.exit_code == 0
        args, kwargs = mock_stream.call_args
        assert args[0] == "/api/chat/sessions/c1/files/download"
        assert args[1] == "report.csv"
        assert kwargs == {"path": "outputs/report.csv"}
        assert json.loads(result.stdout) == {"path": "report.csv", "size_bytes": 42}

    def test_download_to_explicit_path(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        dest = tmp_path / "mine.csv"
        with patch("cli.commands.chat.api_get_stream", autospec=True, return_value=7) as mock_stream:
            result = runner.invoke(
                app, ["chat", "sessions", "files", "download", "c1", "report.csv", "--to", str(dest), "--json"]
            )
        assert result.exit_code == 0
        assert mock_stream.call_args.args[1] == str(dest)

    def test_download_refuses_to_overwrite_without_force(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "report.csv").write_text("existing")
        with patch("cli.commands.chat.api_get_stream", autospec=True) as mock_stream:
            result = runner.invoke(app, ["chat", "sessions", "files", "download", "c1", "report.csv", "--json"])
        assert result.exit_code == 1
        assert mock_stream.call_count == 0
        assert json.loads(result.stdout)["error"] == "file_exists"

    def test_download_force_overwrites(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "report.csv").write_text("existing")
        with patch("cli.commands.chat.api_get_stream", autospec=True, return_value=3) as mock_stream:
            result = runner.invoke(
                app, ["chat", "sessions", "files", "download", "c1", "report.csv", "--force", "--json"]
            )
        assert result.exit_code == 0
        assert mock_stream.call_count == 1


class TestTranscript:
    def test_transcript_is_the_web_copy_layout(self):
        md = chat_mod.render_transcript(
            [
                {"role": "user", "content": "What was Q3 revenue?", "created_at": "2026-09-15T10:00:00+00:00"},
                {"role": "assistant", "content": "It was up 12%.", "created_at": "2026-09-15T10:00:04+00:00"},
            ]
        )
        lines = md.splitlines()
        assert lines[0] == "## You · 2026-09-15T10:00:00+00:00"
        assert "What was Q3 revenue?" in md
        assert "## Agnes · 2026-09-15T10:00:04+00:00" in md
        assert "It was up 12%." in md

    def test_transcript_strips_the_next_actions_trailer(self):
        md = chat_mod.render_transcript(
            [
                {
                    "role": "assistant",
                    "content": "Here you go.\n```next_actions\n- Break it down\n```",
                    "created_at": "t",
                }
            ]
        )
        assert "next_actions" not in md
        assert "Break it down" not in md
        assert "Here you go." in md

    def test_transcript_renders_a_tool_call_as_a_details_block(self):
        md = chat_mod.render_transcript(
            [
                {
                    "role": "assistant",
                    "content": "Done.",
                    "created_at": "t",
                    "tool_calls": [{"tool": "Bash", "args": {"command": "agnes query 'select 1'"}}],
                }
            ]
        )
        assert "<details><summary>tool: Querying data (Bash)</summary>" in md
        assert '"command": "agnes query \'select 1\'"' in md
        assert "</details>" in md

    def test_transcript_skips_cancelled_marker_tool_calls(self):
        md = chat_mod.render_transcript(
            [{"role": "assistant", "content": "Stopped.", "created_at": "t", "tool_calls": [{"cancelled": True}]}]
        )
        assert "<details>" not in md

    def test_command_pages_until_the_server_stops(self):
        pages = [
            {"messages": [{"role": "user", "content": "a", "created_at": "t"}], "next_cursor": "c2"},
            {"messages": [{"role": "assistant", "content": "b", "created_at": "t"}], "next_cursor": None},
        ]
        calls = []

        def _fake(path, **params):
            if path == "/api/chat/sessions":
                return {"sessions": [], "next_cursor": None}
            calls.append(params)
            return pages.pop(0)

        with patch("cli.commands.chat.api_get_json", side_effect=_fake):
            result = runner.invoke(app, ["chat", "transcript", "c1", "--json"])
        assert result.exit_code == 0
        assert len(json.loads(result.stdout)["messages"]) == 2, "transcript is never capped (spec §5.3)"
        assert calls[0] == {"limit": chat_mod._TRANSCRIPT_PAGE_SIZE}
        assert calls[1] == {"limit": chat_mod._TRANSCRIPT_PAGE_SIZE, "cursor": "c2"}

    def test_command_tolerates_an_older_server_bare_array(self):
        """task-5-review Important 2: a server that predates paging ignores
        `limit`/`cursor` and answers the bare, already-complete array. The
        old `body.get("messages", [])` read this as "empty, keep paging"
        (an infinite key miss, broken by `if not cursor: break` into a
        SILENT empty transcript) — `_paged_rows` must take the bare array as
        the whole answer instead."""

        def _fake(path, **params):
            if path == "/api/chat/sessions":
                return {"sessions": [], "next_cursor": None}
            return [{"role": "user", "content": "hi", "created_at": "t"}]

        with patch("cli.commands.chat.api_get_json", side_effect=_fake):
            result = runner.invoke(app, ["chat", "transcript", "c1", "--json"])
        assert result.exit_code == 0
        assert json.loads(result.stdout)["messages"] == [{"role": "user", "content": "hi", "created_at": "t"}]

    def test_command_human_output_is_the_rendered_markdown(self):
        with patch(
            "cli.commands.chat.api_get_json",
            return_value={"messages": [{"role": "user", "content": "hi", "created_at": "t"}], "next_cursor": None},
        ):
            result = runner.invoke(app, ["chat", "transcript", "c1"])
        assert result.exit_code == 0
        assert "## You · t" in result.stdout
        assert "hi" in result.stdout

    def test_command_includes_the_header_with_the_session_title(self):
        def _fake(path, **params):
            if path == "/api/chat/sessions":
                return {"sessions": [{"id": "c1", "title": "Q3 revenue"}], "next_cursor": None}
            return {"messages": [{"role": "user", "content": "hi", "created_at": "t"}], "next_cursor": None}

        with patch("cli.commands.chat.api_get_json", side_effect=_fake):
            result = runner.invoke(app, ["chat", "transcript", "c1"])
        assert result.exit_code == 0
        assert "# Q3 revenue" in result.stdout
        assert "Session: `c1`" in result.stdout
        assert "Exported: " in result.stdout

    def test_command_falls_back_to_untitled_chat(self):
        def _fake(path, **params):
            if path == "/api/chat/sessions":
                return {"sessions": [], "next_cursor": None}
            return {"messages": [{"role": "user", "content": "hi", "created_at": "t"}], "next_cursor": None}

        with patch("cli.commands.chat.api_get_json", side_effect=_fake):
            result = runner.invoke(app, ["chat", "transcript", "c1"])
        assert result.exit_code == 0
        assert f"# {chat_mod.UNTITLED_CHAT_LABEL}" in result.stdout

    def test_command_not_found_error(self):
        """task-13 brief parked item: `--json` no longer calls
        `/api/chat/sessions` at all (see `test_json_never_walks_session_list`
        below), so this pins the 404 on the ONLY call `--json` still makes —
        `GET .../messages` — rather than coincidentally getting it from a
        session-list lookup that `--json` used to perform too."""
        from cli.v2_client import V2ClientError

        def _boom(path, **params):
            assert path == "/api/chat/sessions/nope/messages", f"unexpected call to {path} under --json"
            raise V2ClientError(status_code=404, body={})

        with patch("cli.commands.chat.api_get_json", side_effect=_boom):
            result = runner.invoke(app, ["chat", "transcript", "nope", "--json"])
        assert result.exit_code == 1
        assert json.loads(result.stdout)["error"] == "not_found"

    def test_json_never_walks_session_list(self):
        """`--json` emits `{"messages": [...]}` only — no title, no header —
        so it must never call `_find_session_row`'s exhaustive session-list
        lookup (task-13 brief parked item)."""
        calls = []

        def _fake(path, **params):
            calls.append(path)
            return {"messages": [{"role": "user", "content": "hi", "created_at": "t"}], "next_cursor": None}

        with patch("cli.commands.chat.api_get_json", side_effect=_fake):
            result = runner.invoke(app, ["chat", "transcript", "c1", "--json"])
        assert result.exit_code == 0
        assert calls == ["/api/chat/sessions/c1/messages"], "must not call /api/chat/sessions under --json"

    def test_whitespace_only_title_falls_back_to_untitled(self):
        """Matches the web's own fallback (`app/web/router.py`:
        `(s.title or "").strip() or "Untitled chat"`) — a whitespace-only
        title renders as "Untitled chat" on both surfaces."""

        def _fake(path, **params):
            if path == "/api/chat/sessions":
                return {"sessions": [{"id": "c1", "title": "   "}], "next_cursor": None}
            return {"messages": [{"role": "user", "content": "hi", "created_at": "t"}], "next_cursor": None}

        with patch("cli.commands.chat.api_get_json", side_effect=_fake):
            result = runner.invoke(app, ["chat", "transcript", "c1"])
        assert result.exit_code == 0
        assert f"# {chat_mod.UNTITLED_CHAT_LABEL}" in result.stdout

    def test_header_omitted_when_neither_title_nor_chat_id_given(self):
        """`render_transcript(messages)` alone stays message-body-only — the
        pinned `(messages: list[dict]) -> str` interface."""
        md = chat_mod.render_transcript([{"role": "user", "content": "hi", "created_at": "t"}])
        assert not md.startswith("# ")  # no H1 title line ("## You · ..." headings are unaffected)
        assert "Session:" not in md
        assert "Exported:" not in md

    def test_golden_transcript_with_header_and_tool_call(self):
        """Pins the WHOLE document — header, message headings, trailer strip
        and the tool-call `<details>` block together — not just substrings
        (task-5-review F5/F6)."""
        md = chat_mod.render_transcript(
            [
                {"role": "user", "content": "What was Q3 revenue?", "created_at": "2026-09-15T10:00:00+00:00"},
                {
                    "role": "assistant",
                    "content": "It was up 12%.\n```next_actions\n- Break it down\n```",
                    "created_at": "2026-09-15T10:00:04+00:00",
                    "tool_calls": [{"tool": "Bash", "args": {"command": "agnes query 'select 1'"}}],
                },
            ],
            title="Q3 revenue",
            chat_id="c1",
            exported_at="2026-09-15T10:05:00+00:00",
        )
        assert md == (
            "# Q3 revenue\n"
            "\n"
            "Session: `c1`\n"
            "Exported: 2026-09-15T10:05:00+00:00\n"
            "\n"
            "## You · 2026-09-15T10:00:00+00:00\n"
            "\n"
            "What was Q3 revenue?\n"
            "\n"
            "## Agnes · 2026-09-15T10:00:04+00:00\n"
            "\n"
            "It was up 12%.\n"
            "\n"
            "<details><summary>tool: Querying data (Bash)</summary>\n"
            "\n"
            "```json\n"
            '{\n  "command": "agnes query \'select 1\'"\n}\n'
            "```\n"
            "\n"
            "</details>\n"
        )


class TestTranscriptLabelDriftGuard:
    """chat.js is the OTHER half of "one owner" (§3.2): `render_transcript`'s
    tool-label tables are a hand port of `_TOOL_LABELS`/`_BASH_COMMAND_LABELS`
    (`app/web/static/js/chat.js`), and nothing before this test failed when
    either side added a tool or changed a label (task-5-review F5)."""

    @staticmethod
    def _js_source() -> str:
        return Path("app/web/static/js/chat.js").read_text(encoding="utf-8")

    @staticmethod
    def _bracketed_block(js: str, const_name: str) -> str:
        m = re.search(rf"const {const_name} = ([{{\[])", js)
        assert m, f"could not find `const {const_name}` in chat.js"
        opener = m.group(1)
        closer = "}" if opener == "{" else "]"
        depth = 0
        i = m.end() - 1
        while True:
            if js[i] == opener:
                depth += 1
            elif js[i] == closer:
                depth -= 1
                if depth == 0:
                    break
            i += 1
        return js[m.end() : i]

    def test_tool_labels_match_chat_js(self):
        block = self._bracketed_block(self._js_source(), "_TOOL_LABELS")
        pairs = re.findall(r'(?:"([^"]+)"|(\w+))\s*:\s*"((?:[^"\\]|\\.)*)"', block)
        js_labels = {(a or b): v for a, b, v in pairs}
        assert js_labels == chat_mod._TOOL_LABELS

    def test_bash_command_labels_match_chat_js(self):
        block = self._bracketed_block(self._js_source(), "_BASH_COMMAND_LABELS")
        js_pairs = re.findall(r'\[\s*"((?:[^"\\]|\\.)*)"\s*,\s*"((?:[^"\\]|\\.)*)"\s*\]', block)
        assert js_pairs == chat_mod._BASH_COMMAND_LABELS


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
