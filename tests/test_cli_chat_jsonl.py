"""Real-subprocess tests for `agnes chat --jsonl` against a scriptable local server.

Every scenario here spawns the actual `agnes chat <slug> --jsonl` (or
`--session <id> --jsonl`) CLI as a subprocess (`spawn()` in
`tests/chat_jsonl_fake_server.py`) and drives it over its real stdin/stdout,
against a real local HTTP server (`FakeAgnes`) standing in for the Agnes API.
Nothing here imports `cli.commands.chat_jsonl` directly — that is what
`tests/test_cli_chat_jsonl_unit.py` covers. This file proves the wire
protocol end to end: process startup, one JSON command per stdin line, one
JSON record per stdout line, signal handling, and shutdown.

Every `Child.read`/`read_until` call carries an explicit deadline and raises
`AssertionError` rather than hang, so a genuinely broken implementation
fails in seconds. The only two `time.sleep` calls in this file are called
out inline as the two the task brief allows (a negative check that a
latched cancel hasn't reached the server yet, and letting an undrained
stdout pipe actually fill) — everything else synchronizes on the record
stream or a `threading.Event` the fake server blocks on.
"""

from __future__ import annotations

import json
import signal
import sys
import threading
import time

import pytest

from tests.chat_jsonl_fake_server import Child, FakeAgnes, spawn


@pytest.fixture
def fake():
    server = FakeAgnes().start()
    try:
        yield server
    finally:
        server.stop()


def _test_failed(request: pytest.FixtureRequest) -> bool:
    for phase in ("setup", "call"):
        rep = getattr(request.node, f"rep_{phase}", None)
        if rep is not None and rep.failed:
            return True
    return False


@pytest.fixture
def child_factory(fake, request):
    children: list[Child] = []

    def factory(*argv: str, env_extra: dict[str, str] | None = None) -> Child:
        child = spawn(fake, *argv, env_extra=env_extra)
        children.append(child)
        return child

    yield factory

    failed = _test_failed(request)
    for child in children:
        child.stop_reading()
        # `kill()` first: the child's stderr write end only reaches EOF once
        # the process is gone, so reading it before that would block on a
        # still-running (possibly wedged) process instead of diagnosing it.
        child.kill()
        if failed:
            stderr = child.stderr_text()
            if stderr:
                sys.stderr.write(f"\n--- child stderr (pid={child.proc.pid}, argv={child.proc.args!r}) ---\n")
                sys.stderr.write(stderr)


def _turn_ok(*extra_ids):
    return {
        "events": [
            {"id": "s1:1", "data": {"type": "RUN_STARTED"}},
            {"id": "s1:2", "data": {"type": "TEXT_MESSAGE_CONTENT", "delta": "po"}},
            {"id": "s1:3", "data": {"type": "TEXT_MESSAGE_CONTENT", "delta": "ng"}},
            {"id": "s1:4", "data": {"type": "TEXT_MESSAGE_END", "content": "pong"}},
            {"id": "s1:5", "data": {"type": "RUN_FINISHED"}},
        ]
    }


class TestStartup:
    def test_hello_before_any_request_then_session(self, fake, child_factory):
        c = child_factory("bot", "--jsonl")
        hello = c.read()
        assert hello["type"] == "HELLO" and hello["protocol"] == 1 and hello["op_id"] is None
        sess = c.read()
        assert (
            sess["type"] == "SESSION"
            and sess["resumed"] is False
            and sess["agent_slug"] == "bot"
            and sess["messages"] == []
        )
        assert [r[1] for r in fake.requests] == ["/api/v1/agents/bot/sessions", "/api/v1/sessions/s1"]
        c.close_stdin()
        assert c.read()["reason"] == "eof" and c.exit_code() == 0
        assert not any(m == "DELETE" for m, _, _ in fake.requests)

    def test_protocol_mismatch_makes_no_request(self, fake, child_factory):
        c = child_factory("bot", "--jsonl", "--protocol", "2")
        recs = c.read_until("CLI_EXIT")
        assert [r["type"] for r in recs] == ["HELLO", "FATAL", "CLI_EXIT"] and recs[1]["code"] == "protocol_unsupported"
        assert c.exit_code() == 2 and fake.requests == []

    def test_resume_carries_history_and_caps(self, fake, child_factory):
        fake.script["messages"] = [
            {"id": str(i), "role": "user", "content": "m", "tool_calls": None, "created_at": "t"} for i in range(230)
        ]
        c = child_factory("--session", "s1", "--jsonl")
        c.read()
        sess = c.read()
        assert sess["resumed"] is True and sess["agent_slug"] is None and len(sess["messages"]) == 200
        assert sess["history_truncated"] is True

    def test_startup_failure_after_create_reports_session_id(self, fake, child_factory):
        fake.script["get_status"] = 500
        c = child_factory("bot", "--jsonl")
        recs = c.read_until("CLI_EXIT")
        assert recs[1]["type"] == "FATAL" and recs[1]["session_id"] == "s1" and c.exit_code() == 1

    def test_exit_during_slow_create_aborts(self, fake, child_factory):
        fake.script["create_hold"] = threading.Event()  # server blocks POST /sessions until set
        c = child_factory("bot", "--jsonl")
        c.read()
        c.send({"op": "exit", "op_id": "e"})
        # the CLI has not read stdin yet (SESSION not out); SIGTERM is the client's way to abort a slow startup
        c.proc.send_signal(signal.SIGTERM)
        assert c.exit_code(timeout=5) == 143
        fake.script["create_hold"].set()


class TestTurns:
    def _open(self, fake, child_factory):
        c = child_factory("bot", "--jsonl")
        c.read()
        c.read()
        return c

    def test_full_turn_then_immediate_second_send_is_admitted(self, fake, child_factory):
        fake.script["turns"] = [_turn_ok(), _turn_ok()]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "ping"})
        recs = c.read_until("TURN_END", "t1")
        assert [r["type"] for r in recs] == ["EVENT"] * 5 + ["TURN_END"] and recs[0]["sse_id"] == "s1:1"
        assert recs[-1]["outcome"] == "finished" and recs[-1]["remote_state"] == "stopped"
        c.send({"op": "send", "op_id": "t2", "input": "ping"})
        recs2 = c.read_until("TURN_END", "t2")
        assert all(r["op_id"] == "t2" for r in recs2) and recs2[-1]["outcome"] == "finished"

    def test_8mib_of_deltas_are_read_completely(self, fake, child_factory):
        fake.script["turns"] = [{"big": 8 * 1024 * 1024}]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "big"})
        recs = c.read_until("TURN_END", "t1", timeout=60)
        total = sum(len(r["event"].get("delta", "")) for r in recs if r["type"] == "EVENT")
        assert total >= 8 * 1024 * 1024 and recs[-1]["outcome"] == "finished"

    def test_409_is_rejected_not_uncertain_and_not_cancellable(self, fake, child_factory):
        fake.script["turns"] = [{"status": 409}, _turn_ok()]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        te = c.read_until("TURN_END", "t1")[-1]
        assert (te["request_state"], te["remote_state"], te["error"]["status"]) == ("rejected", "not_started", 409)
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        assert c.read()["code"] == "stale_target"
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        assert c.read_until("TURN_END", "t2")[-1]["outcome"] == "finished"
        assert not any(p.endswith("/cancel") for _, p, _ in fake.requests)

    def test_5xx_is_unknown_and_marks_uncertain(self, fake, child_factory):
        fake.script["turns"] = [{"status": 504, "body": "gateway timeout"}]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        te = c.read_until("TURN_END", "t1")[-1]
        assert (te["request_state"], te["remote_state"]) == ("unknown", "unknown") and te["error"]["body"] == {
            "text": "gateway timeout"
        }
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        assert c.read()["code"] == "session_uncertain"

    def test_truncated_stream(self, fake, child_factory):
        fake.script["turns"] = [{"events": _turn_ok()["events"][:2], "close_without_terminal": True}]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        assert c.read_until("TURN_END", "t1")[-1]["outcome"] == "truncated"

    @pytest.mark.xfail(
        strict=True,
        reason=(
            "defect: cli/client.py::api_post_sse silently swallows a data: record that "
            "fails to json.loads (only a stderr warning, no count returned to the caller), "
            "so run_turn/TURN_END.dropped_records never learns about it — actual dropped_records "
            "is 3, not the 4 the protocol doc implies for this scenario"
        ),
    )
    def test_malformed_and_oversized_payloads_flag_stream_incomplete(self, fake, child_factory):
        # `raw_records` is a fake-server escape hatch: the handler writes
        # those strings verbatim after the SSE headers, bypassing the
        # normal `events` formatting so we can send wire-level garbage.
        fake.script["turns"] = [
            {
                "raw_records": [
                    "data: [1,2]\n\n",
                    "data: null\n\n",
                    "data: {broken\n\n",
                    "data: " + json.dumps({"type": "TOOL_CALL_END", "result": "y" * (4 * 1024 * 1024 + 1)}) + "\n\n",
                    'data: {"type": "RUN_FINISHED"}\n\n',
                ]
            }
        ]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        recs = c.read_until("TURN_END", "t1", timeout=30)
        assert recs[-1]["stream_complete"] is False and recs[-1]["dropped_records"] == 4
        assert any(r["type"] == "EVENT" and r["event"].get("truncated") for r in recs)


class TestCancel:
    def _open(self, fake, child_factory):
        c = child_factory("bot", "--jsonl")
        c.read()
        c.read()
        return c

    def test_cancel_during_stream(self, fake, child_factory):
        turn = _turn_ok()
        turn["hold_after"] = 2
        turn["events"] = turn["events"][:2] + [
            {"id": "s1:9", "data": {"type": "RUN_ERROR", "message": "cancelled", "code": "cancelled"}}
        ]
        fake.script["turns"] = [turn]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.read_until("EVENT", "t1")
        c.read()  # two events out, server now holds
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        ack = c.read_until("OP_RESULT", "c1")[-1]
        assert ack["result"] == {"request_sent": True, "applied": None}
        fake.release.set()
        te = c.read_until("TURN_END", "t1")[-1]
        assert te["outcome"] == "run_error" and te["remote_state"] == "unknown" and te["error"]["code"] == "cancelled"
        assert any(p.endswith("/cancel") for _, p, _ in fake.requests)

    def test_cancel_latched_before_headers_is_dispatched_after_headers(self, fake, child_factory):
        fake.script["messages_hold"] = threading.Event()  # server delays the 200 headers
        # `hold_after` keeps t1 running once headers do arrive, so the
        # now-dispatched cancel has something to still target instead of
        # racing this loopback turn's own near-instant completion.
        turn = _turn_ok()
        turn["hold_after"] = 2
        fake.script["turns"] = [turn]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        time.sleep(0.2)  # the ONLY sleep in the file: proves nothing arrived yet at the server for /cancel
        assert not any(p.endswith("/cancel") for _, p, _ in fake.requests)
        fake.script["messages_hold"].set()
        c.read_until("OP_RESULT", "c1")
        paths = [p for _, p, _ in fake.requests]
        assert paths.index("/api/v1/sessions/s1/messages") < paths.index("/api/v1/sessions/s1/cancel")
        fake.release.set()  # let the held turn finish so its connection thread doesn't linger

    def test_delayed_cancel_gates_next_send_and_lands_before_next_messages(self, fake, child_factory):
        fake.script["cancel_hold"] = threading.Event()
        # `hold_after` keeps t1 admitted-but-running until we explicitly
        # release it below — without it this loopback turn can finish
        # before the "cancel" command even gets processed, which would
        # make the whole scenario (a pending cancel outliving its turn)
        # nondeterministic rather than something this test controls.
        turn = _turn_ok()
        turn["hold_after"] = 2
        fake.script["turns"] = [turn, _turn_ok()]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.read_until("EVENT", "t1")
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        fake.release.set()  # let t1 continue and finish naturally while /cancel is held
        c.read_until("TURN_END", "t1")
        c.send({"op": "send", "op_id": "t2", "input": "y"})
        assert c.read()["code"] == "cancel_pending"
        fake.script["cancel_hold"].set()
        c.read_until("OP_RESULT", "c1")
        c.send({"op": "send", "op_id": "t3", "input": "y"})
        c.read_until("TURN_END", "t3")
        paths = [p for _, p, _ in fake.requests]
        assert paths.index("/api/v1/sessions/s1/cancel") < len(paths) - 1 and paths[-1].endswith("/messages")

    def test_cancel_clears_uncertain_but_reports_applied_null(self, fake, child_factory):
        fake.script["turns"] = [{"events": _turn_ok()["events"][:2], "close_without_terminal": True}, _turn_ok()]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        assert c.read_until("TURN_END", "t1")[-1]["outcome"] == "truncated"
        c.send({"op": "history", "op_id": "h1"})
        c.read_until("OP_RESULT", "h1")
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        assert c.read()["code"] == "session_uncertain"  # history did NOT clear it
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        assert c.read_until("OP_RESULT", "c1")[-1]["result"] == {"request_sent": True, "applied": None}
        c.send({"op": "send", "op_id": "t3", "input": "x"})
        assert c.read_until("TURN_END", "t3")[-1]["outcome"] == "finished"


class TestNonTurnAndShutdown:
    def _open(self, fake, child_factory, **env):
        c = child_factory("bot", "--jsonl", env_extra=env)
        c.read()
        c.read()
        return c

    def test_upload_and_history(self, fake, child_factory, tmp_path):
        f = tmp_path / "d.csv"
        f.write_text("a\n1\n")
        c = self._open(fake, child_factory)
        c.send({"op": "upload", "op_id": "u1", "path": str(f), "as_table": "t"})
        assert c.read_until("OP_RESULT", "u1")[-1]["result"] == {"ok": True}
        c.send({"op": "upload", "op_id": "u2", "path": str(tmp_path / "missing")})
        assert c.read_until("CLI_ERROR", "u2")[-1]["code"] == "upload_failed"
        c.send({"op": "history", "op_id": "h1"})
        assert c.read_until("OP_RESULT", "h1")[-1]["result"]["state"] == "active"

    def test_cancel_is_answered_while_upload_is_held(self, fake, child_factory, tmp_path):
        f = tmp_path / "d.csv"
        f.write_text("a\n")
        fake.script["upload_hold"] = threading.Event()
        # `hold_after` keeps the turn admitted-but-running so the cancel
        # below still has something in flight to target — this loopback
        # turn otherwise finishes within the same instant it's sent.
        turn = _turn_ok()
        turn["hold_after"] = 2
        fake.script["turns"] = [turn]
        c = self._open(fake, child_factory)
        c.send({"op": "upload", "op_id": "u1", "path": str(f)})
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.read_until("EVENT", "t1")
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        assert c.read_until("OP_RESULT", "c1")[-1]["op"] == "cancel"  # arrives before the upload completes
        fake.script["upload_hold"].set()
        c.read_until("OP_RESULT", "u1")
        fake.release.set()  # let the held turn finish so its connection thread doesn't linger

    def test_delete_confirmed_and_failed(self, fake, child_factory):
        c = self._open(fake, child_factory)
        c.send({"op": "delete", "op_id": "d1"})
        recs = c.read_until("CLI_EXIT")
        assert recs[-2]["result"] == {"confirmed": True} and recs[-1]["reason"] == "deleted" and c.exit_code() == 0
        fake.script["delete_status"] = 500
        c2 = self._open(fake, child_factory)
        c2.send({"op": "delete", "op_id": "d1"})
        recs = c2.read_until("CLI_EXIT")
        assert recs[-2]["result"]["confirmed"] is False and c2.exit_code() == 1

    def test_exit_mid_turn_within_deadline_and_nothing_after(self, fake, child_factory):
        turn = _turn_ok()
        turn["hold_after"] = 2
        fake.script["turns"] = [turn]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.read_until("EVENT", "t1")
        t0 = time.monotonic()
        c.send({"op": "exit", "op_id": "e"})
        recs = c.read_until("CLI_EXIT", timeout=5)
        assert time.monotonic() - t0 < 2.5
        te = next(r for r in recs if r["type"] == "TURN_END")
        assert te["outcome"] == "cancelled_locally" and te["request_state"] == "admitted"
        assert c.exit_code() == 0 and c.remaining_output() == b""
        assert not any(m == "DELETE" for m, _, _ in fake.requests)
        fake.release.set()  # release the server's held connection so its thread doesn't linger

    @pytest.mark.xfail(
        strict=True,
        reason=(
            "defect: run_jsonl() writes SESSION, THEN builds _Pool()/_ControlWorker()/"
            "Coordinator() and only then calls _install_signal_handlers() — a signal "
            "delivered in that window (which a client reacting to SESSION as fast as this "
            "test does reliably wins) is handled by Python's/the OS's default disposition "
            "instead of the graceful path: no CLI_EXIT is ever written, confirmed via "
            "stderr instrumentation (reverted) showing SIGINT unwinds as an uncaught "
            "KeyboardInterrupt (raw exit 130 is CPython's own convention, not shutdown()) "
            "and SIGTERM kills the process outright (Popen.returncode -15, no Python "
            "handler installed yet)"
        ),
    )
    @pytest.mark.parametrize("sig,code,reason", [(signal.SIGINT, 130, "sigint"), (signal.SIGTERM, 143, "sigterm")])
    def test_signals(self, fake, child_factory, sig, code, reason):
        c = self._open(fake, child_factory)
        c.proc.send_signal(sig)
        assert c.read_until("CLI_EXIT")[-1]["reason"] == reason and c.exit_code() == code

    def test_epipe_exits_without_hang(self, fake, child_factory):
        turn = _turn_ok()
        turn["hold_after"] = 2
        fake.script["turns"] = [turn]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.read_until("EVENT", "t1")
        c.proc.stdout.close()
        fake.release.set()
        assert c.exit_code(timeout=10) == 1

    def test_undrained_stdout_still_exits_on_sigterm(self, fake, child_factory):
        fake.script["turns"] = [{"big": 8 * 1024 * 1024}]
        c = self._open(fake, child_factory)
        c.stop_reading()  # reader thread stops draining; pipe fills
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        time.sleep(0.5)  # allowed: lets the pipe fill (second and last sleep)
        c.proc.send_signal(signal.SIGTERM)
        assert c.exit_code(timeout=5) == 143

    def test_version_floor_on_second_send_is_fatal_exit_2(self, fake, child_factory):
        t2 = _turn_ok()
        # Both headers are required: `_check_version_headers` (cli/client.py)
        # bails out early unless BOTH X-Agnes-Latest-Version and
        # X-Agnes-Min-Version are present on the response.
        t2["headers"] = {"X-Agnes-Min-Version": "999.0.0", "X-Agnes-Latest-Version": "999.0.0"}
        fake.script["turns"] = [_turn_ok(), t2]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.read_until("TURN_END", "t1")
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        recs = c.read_until("CLI_EXIT")
        assert any(r["type"] == "FATAL" and r["code"] == "version_floor" for r in recs) and c.exit_code() == 2

    def test_validation_errors_keep_loop_alive(self, fake, child_factory):
        fake.script["turns"] = [_turn_ok()]
        c = self._open(fake, child_factory)
        c.proc.stdin.write(b"not json\n")
        c.proc.stdin.write(b'{"op":"send"}\n')
        c.proc.stdin.flush()
        assert c.read()["reason"] == "not_json_object" and c.read()["reason"] == "missing_op_id"
        c.send({"op": "history", "op_id": "dup"})
        c.read_until("OP_RESULT", "dup")
        c.send({"op": "history", "op_id": "dup"})
        r = c.read()
        assert r["reason"] == "duplicate_op_id" and r["op_id"] is None and r["rejected_op_id"] == "dup"
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        assert c.read_until("TURN_END", "t1")[-1]["outcome"] == "finished"
