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
import os
import re
import shutil
import signal
import sys
import threading
import time

import pytest

from tests.chat_jsonl_fake_server import Child, FakeAgnes, spawn
from tests.test_cli_chat_jsonl_goldens import FIXTURES, _normalize


@pytest.fixture
def fake():
    server = FakeAgnes().start()
    try:
        yield server
        # A scenario-script bug (a turn no test scripted, a missing
        # `script` key, ...) would otherwise present to the CLI as an
        # ordinary closed connection — indistinguishable from the many
        # *legitimate* disconnects these tests assert on. Fail loudly
        # instead, with the recorded type/message/path.
        assert server.errors == [], f"fake server recorded unexpected errors: {server.errors}"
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
        if child.config_dir is not None:
            shutil.rmtree(child.config_dir, ignore_errors=True)


def _turn_ok():
    return {
        "events": [
            {"id": "s1:1", "data": {"type": "RUN_STARTED"}},
            {"id": "s1:2", "data": {"type": "TEXT_MESSAGE_CONTENT", "delta": "po"}},
            {"id": "s1:3", "data": {"type": "TEXT_MESSAGE_CONTENT", "delta": "ng"}},
            {"id": "s1:4", "data": {"type": "TEXT_MESSAGE_END", "content": "pong"}},
            {"id": "s1:5", "data": {"type": "RUN_FINISHED"}},
        ]
    }


_TRACEBACK_HINT_RE = re.compile(r"Full traceback: \S+")


def _redact_hint_path(record: dict) -> dict:
    """Replace a recorder-machine absolute path in `error.hint` with `<path>`.

    `cli/client.py::_translate_transport_error` always ends its `hint` with
    `Full traceback: <path under AGNES_CONFIG_DIR>/last-error.log` — a fresh
    temp directory per test run (and per machine that regenerates the
    fixture). Redacting it here, before either writing or comparing, keeps
    the committed fixture itself free of any machine-specific path, so
    `tests/test_cli_chat_jsonl_goldens.py::_normalize` only needs to blank
    `error.hint` for `transport_error` rows, not scrub paths out of it.
    """
    err = record.get("error")
    if isinstance(err, dict) and isinstance(err.get("hint"), str):
        hint = _TRACEBACK_HINT_RE.sub("Full traceback: <path>", err["hint"])
        if hint != err["hint"]:
            return {**record, "error": {**err, "hint": hint}}
    return record


def _record_transcript(records: list[dict], path) -> None:
    """Regenerate or verify one golden transcript fixture (`tests/fixtures/chat_jsonl/*.jsonl`).

    `records` is every stdout record of one full `--jsonl` session, in the
    order the calling test observed them while driving the scenario (the
    same `fake.script` setups as the matching test elsewhere in this file).
    Re-encoded with the exact framing `cli/commands/chat_jsonl.py` itself
    uses (`json.dumps(record, ensure_ascii=False, separators=(",", ":"))`,
    one line each) this is byte-for-byte what the child wrote to stdout,
    since `json.loads` preserves key order and neither `ensure_ascii` nor
    the separators differ from the original encoding — modulo `_redact_hint_path`
    normalizing away the recorder's own temp-directory path in `error.hint`.

    With `AGNES_REGEN_GOLDENS=1` the bytes are written to `path`; otherwise
    the recorded transcript must equal the committed fixture, modulo the
    free fields `tests/test_cli_chat_jsonl_goldens.py` documents (`_normalize`:
    `cli_version`, `EVENT.sse_id`).
    """
    records = [_redact_hint_path(r) for r in records]
    raw = b"".join(json.dumps(r, ensure_ascii=False, separators=(",", ":")).encode() + b"\n" for r in records)
    if os.environ.get("AGNES_REGEN_GOLDENS") == "1":
        path.write_bytes(raw)
        return
    fixture_lines = [line for line in path.read_bytes().split(b"\n") if line]
    fixture = [json.loads(line) for line in fixture_lines]
    assert [_normalize(r) for r in records] == [_normalize(r) for r in fixture], (
        f"{path.name} is stale; regenerate with AGNES_REGEN_GOLDENS=1 "
        f".venv/bin/pytest tests/test_cli_chat_jsonl.py -k Golden -q"
    )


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

    def test_signal_during_slow_create_aborts_with_cli_exit(self, fake, child_factory):
        fake.script["create_hold"] = threading.Event()  # server blocks POST /sessions until set
        c = child_factory("bot", "--jsonl")
        c.read()
        # SIGTERM is the client's way to abort a slow startup. Nothing is
        # written to stdin here on purpose: `exit` is also a startup-abort
        # trigger now, so sending both would make which one ends startup
        # (and therefore `CLI_EXIT.reason`) a race.
        c.proc.send_signal(signal.SIGTERM)
        # Signal handlers are installed BEFORE HELLO is written (and before
        # any network call), so reading HELLO above is proof they are armed.
        # `_open_session` is still blocked on the held POST, so the startup
        # deadline fires — and, per the protocol, it writes the framed
        # `CLI_EXIT` itself rather than force-exiting silently.
        rec = c.read(timeout=5)
        assert rec["type"] == "CLI_EXIT" and rec["reason"] == "sigterm" and rec["exit_code"] == 143
        # `exit_code()` is the raw, unnormalized return code: a real
        # `os._exit(143)` is a positive 143, while an unhandled raw kill
        # (handler never installed, or never ran) would show up as the
        # negative `-15`; `signaled()` makes that distinction explicit.
        assert c.exit_code(timeout=5) == 143
        assert c.signaled() is None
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

    def test_shutdown_reports_drops_already_seen(self, fake, child_factory):
        """Devin round 5: a `TURN_END` written by shutdown used to hard-code
        `dropped_records: 0` / `stream_complete: true`, so a client trusted
        an answer the CLI already knew was incomplete. The oversized record
        below is dropped, the server then holds the stream, and the `exit`
        arrives before any terminal event."""
        fake.script["turns"] = [
            {
                "events": [
                    {"id": "s1:1", "data": {"type": "TOOL_CALL_END", "result": "y" * (4 * 1024 * 1024 + 1)}},
                    {"id": "s1:2", "data": {"type": "RUN_FINISHED"}},
                ],
                "hold_after": 1,  # the second event is never written until `release`
            }
        ]
        c = self._open(fake, child_factory)
        try:
            c.send({"op": "send", "op_id": "t1", "input": "x"})
            # the placeholder EVENT is proof the drop was already counted
            ev = c.read_until("EVENT", "t1", timeout=30)[-1]
            assert ev["event"]["truncated"] is True
            c.send({"op": "exit", "op_id": "e1"})
            te = c.read_until("TURN_END", "t1", timeout=10)[-1]
            assert te["outcome"] == "cancelled_locally"
            assert te["dropped_records"] == 1 and te["stream_complete"] is False
            assert c.read()["type"] == "CLI_EXIT" and c.exit_code() == 0
        finally:
            fake.release.set()  # let the held handler thread finish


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
        # Same barrier as `test_golden_cancel_turn_end_first`, and for the
        # same reason: `cancel_received` is set by the fake the instant the
        # `/cancel` request arrives, which can only happen after the
        # coordinator reserved the pending-cancel slot AND its control
        # worker re-validated the target as still running. Releasing t1
        # before that re-validation lets the turn finish first, and
        # `_dispatch_cancel` then correctly resolves the cancel as
        # `stale_target` without ever POSTing — which is the product
        # behaving as designed, but not the scenario under test here.
        assert fake.cancel_received.wait(5), "the CLI never dispatched /cancel"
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
    def _open(self, fake, child_factory):
        c = child_factory("bot", "--jsonl")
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

    def test_upload_deadline_frees_the_lane_over_a_real_socket(self, fake, child_factory, tmp_path):
        """Devin round 3: an expired call must cancel its own request, not
        leak the thread and socket. Over a real socket: the upload deadline
        expires while the server holds the response, the op resolves, and
        the session keeps working — including a second upload on the same
        (single-threaded) lane."""
        f = tmp_path / "d.csv"
        f.write_text("a\n1\n")
        hold = threading.Event()
        fake.script["upload_hold"] = hold  # server sits on the response
        c = child_factory("bot", "--jsonl", env_extra={"AGNES_CHAT_JSONL_UPLOAD_DEADLINE_S": "0.3"})
        c.read()
        c.read()
        try:
            c.send({"op": "upload", "op_id": "u1", "path": str(f)})
            r = c.read_until("CLI_ERROR", "u1")[-1]
            assert r["code"] == "transport_error" and r["reason"] == "deadline"
            fake.script["upload_hold"] = None  # the next upload is answered normally
            hold.set()  # release the held handler thread
            c.send({"op": "upload", "op_id": "u2", "path": str(f)})
            assert c.read_until("OP_RESULT", "u2")[-1]["result"] == {"ok": True}
        finally:
            fake.script["upload_hold"] = None
            hold.set()
        c.send({"op": "exit", "op_id": "e1"})
        assert c.read_until("CLI_EXIT")[-1]["exit_code"] == 0 and c.exit_code() == 0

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

    @pytest.mark.parametrize("sig,code,reason", [(signal.SIGINT, 130, "sigint"), (signal.SIGTERM, 143, "sigterm")])
    def test_signals(self, fake, child_factory, sig, code, reason):
        c = self._open(fake, child_factory)
        c.proc.send_signal(sig)
        assert c.read_until("CLI_EXIT")[-1]["reason"] == reason and c.exit_code() == code

    def test_epipe_exits_without_hang(self, fake, child_factory):
        """stdout closed by the client mid-turn: the next record the CLI
        writes gets EPIPE and the process must exit 1, not sit there.

        Synchronised on the SERVER being parked at its hold point (`fake
        .holding`), not on "an EVENT arrived": reading one record proves
        nothing about whether anything is still to come, and if the turn had
        already finished there would be no write left to fail on — the child
        would simply keep running and the assertion below would blame the
        product for the test's own race (CI run 35409252138, shard 3).
        """
        turn = _turn_ok()
        turn["hold_after"] = 2
        fake.script["turns"] = [turn]
        c = self._open(fake, child_factory)
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        c.read_until("EVENT", "t1")
        assert fake.holding.wait(10), "the turn never parked — nothing would be written after the close"

        c.proc.stdout.close()
        fake.release.set()  # the held events now flow into a closed pipe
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


def _held_turn():
    turn = _turn_ok()
    turn["hold_after"] = 2
    return turn


class TestGoldenTranscripts:
    """Record `tests/fixtures/chat_jsonl/*.jsonl`, the goldens shared with the
    macOS desktop's Swift parser tests.

    Every scenario here mirrors an existing one above (`TestTurns`,
    `TestCancel`, `TestNonTurnAndShutdown`) with the same `fake.script`
    setups; this class exists only to pin the exact resulting wire records
    into fixture files via `_record_transcript`. Regenerate all eight with:

        AGNES_REGEN_GOLDENS=1 .venv/bin/pytest tests/test_cli_chat_jsonl.py -k Golden -q

    then verify them normally (unset the env var) and via
    `tests/test_cli_chat_jsonl_goldens.py`.
    """

    def test_golden_success(self, fake, child_factory):
        fake.script["turns"] = [_turn_ok()]
        c = child_factory("bot", "--jsonl")
        records = [c.read(), c.read()]  # HELLO, SESSION
        c.send({"op": "send", "op_id": "t1", "input": "ping"})
        records.extend(c.read_until("TURN_END", "t1"))
        c.send({"op": "exit", "op_id": "e1"})
        records.extend(c.read_until("CLI_EXIT"))
        _record_transcript(records, FIXTURES / "success.jsonl")
        assert c.exit_code() == 0

    def test_golden_cancel_ack_first(self, fake, child_factory):
        """`cancel_hold` released BEFORE the turn: the cancel's `OP_RESULT` precedes `TURN_END`."""
        fake.script["cancel_hold"] = threading.Event()
        fake.script["turns"] = [_held_turn()]
        c = child_factory("bot", "--jsonl")
        records = [c.read(), c.read()]
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        records.extend(c.read_until("EVENT", "t1"))
        records.append(c.read())  # two events out, server now holds
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        fake.script["cancel_hold"].set()  # let the ack answer first
        records.extend(c.read_until("OP_RESULT", "c1"))
        fake.release.set()  # then let the turn finish naturally
        records.extend(c.read_until("TURN_END", "t1"))
        c.send({"op": "exit", "op_id": "e1"})
        records.extend(c.read_until("CLI_EXIT"))
        _record_transcript(records, FIXTURES / "cancel_ack_first.jsonl")

    def test_golden_cancel_turn_end_first(self, fake, child_factory):
        """`cancel_hold` released AFTER the turn: `TURN_END` precedes the cancel's `OP_RESULT`."""
        fake.script["cancel_hold"] = threading.Event()
        fake.script["turns"] = [_held_turn()]
        c = child_factory("bot", "--jsonl")
        records = [c.read(), c.read()]
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        records.extend(c.read_until("EVENT", "t1"))
        records.append(c.read())  # two events out, server now holds
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        # Deterministic, not timing-based: `cancel_received` is set by the
        # fake server the instant the `/cancel` request arrives, which can
        # only happen after the CLI's local pending-cancel state is already
        # registered (the coordinator reserves the slot synchronously
        # before dispatching the HTTP call). Without this wait, releasing
        # the turn right after `send`ing `cancel` races the turn's own
        # near-instant completion against the CLI merely having read the
        # `cancel` line yet — losing that race turns "pending cancel
        # outlives the turn" into a `stale_target` CLI_ERROR instead.
        assert fake.cancel_received.wait(5), "the CLI never dispatched /cancel"
        fake.release.set()  # let the turn finish naturally before the ack
        records.extend(c.read_until("TURN_END", "t1"))
        fake.script["cancel_hold"].set()  # now let the held /cancel respond
        records.extend(c.read_until("OP_RESULT", "c1"))
        c.send({"op": "exit", "op_id": "e1"})
        records.extend(c.read_until("CLI_EXIT"))
        _record_transcript(records, FIXTURES / "cancel_turn_end_first.jsonl")

    def test_golden_transport_uncertain(self, fake, child_factory):
        """A TCP RST right after headers (not a clean EOF) -> `TURN_END transport_error
        admitted unknown`, which marks the session `uncertain`; the next `send` is refused.

        No events are scripted: with any body bytes written first, whether
        they reach the client before the RST invalidates them is a genuine
        loopback timing race (observed both ways across repeated runs),
        which would make the fixture's exact record count nondeterministic.
        Zero body bytes before the reset removes that race entirely — the
        `TURN_END transport_error` classification is what this golden pins,
        not incidental partial content.
        """
        turn = {"events": [], "reset_connection": True}
        fake.script["turns"] = [turn]
        c = child_factory("bot", "--jsonl")
        records = [c.read(), c.read()]
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        te = c.read_until("TURN_END", "t1")
        records.extend(te)
        assert (te[-1]["outcome"], te[-1]["request_state"], te[-1]["remote_state"]) == (
            "transport_error",
            "admitted",
            "unknown",
        )
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        records.append(c.read())  # CLI_ERROR session_uncertain
        c.send({"op": "exit", "op_id": "e1"})
        records.extend(c.read_until("CLI_EXIT"))
        _record_transcript(records, FIXTURES / "transport_uncertain.jsonl")

    def test_golden_rejected_409(self, fake, child_factory):
        fake.script["turns"] = [{"status": 409}, _turn_ok()]
        c = child_factory("bot", "--jsonl")
        records = [c.read(), c.read()]
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        records.extend(c.read_until("TURN_END", "t1"))
        c.send({"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        records.append(c.read())  # stale_target: a 409-rejected send is never a cancel target
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        records.extend(c.read_until("TURN_END", "t2"))
        c.send({"op": "exit", "op_id": "e1"})
        records.extend(c.read_until("CLI_EXIT"))
        _record_transcript(records, FIXTURES / "rejected_409.jsonl")

    def test_golden_fatal_version_floor(self, fake, child_factory):
        t2 = _turn_ok()
        t2["headers"] = {"X-Agnes-Min-Version": "999.0.0", "X-Agnes-Latest-Version": "999.0.0"}
        fake.script["turns"] = [_turn_ok(), t2]
        c = child_factory("bot", "--jsonl")
        records = [c.read(), c.read()]
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        records.extend(c.read_until("TURN_END", "t1"))
        c.send({"op": "send", "op_id": "t2", "input": "x"})
        records.extend(c.read_until("CLI_EXIT"))
        _record_transcript(records, FIXTURES / "fatal_version_floor.jsonl")

    def test_golden_death_without_exit(self, fake, child_factory):
        """`kill -9` mid-turn: the transcript ends after an `EVENT`, no `CLI_EXIT` ever written."""
        fake.script["turns"] = [_held_turn()]
        c = child_factory("bot", "--jsonl")
        records = [c.read(), c.read()]
        c.send({"op": "send", "op_id": "t1", "input": "x"})
        records.extend(c.read_until("EVENT", "t1"))
        records.append(c.read())  # two events out, server now holds
        c.kill()  # SIGKILL: no signal handler runs, so no CLI_EXIT is possible
        while True:
            try:
                records.append(c.read(timeout=2))
            except AssertionError:
                break
        _record_transcript(records, FIXTURES / "death_without_exit.jsonl")
        fake.release.set()  # let the server's held connection thread exit rather than linger

    def test_golden_validation_errors(self, fake, child_factory):
        """Three rejected stdin lines back to back never disturb the loop, then `exit`."""
        c = child_factory("bot", "--jsonl")
        records = [c.read(), c.read()]
        c.proc.stdin.write(b"not json\n")
        c.proc.stdin.flush()
        records.append(c.read())  # not_json_object
        c.proc.stdin.write(b'{"op":"send"}\n')
        c.proc.stdin.flush()
        records.append(c.read())  # missing_op_id
        c.send({"op": "history", "op_id": "dup"})
        records.extend(c.read_until("OP_RESULT", "dup"))
        c.send({"op": "history", "op_id": "dup"})
        records.append(c.read())  # duplicate_op_id: op_id null, rejected_op_id="dup"
        c.send({"op": "exit", "op_id": "e1"})
        records.extend(c.read_until("CLI_EXIT"))
        _record_transcript(records, FIXTURES / "validation_errors.jsonl")
