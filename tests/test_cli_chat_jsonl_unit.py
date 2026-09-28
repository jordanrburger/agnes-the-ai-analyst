from __future__ import annotations

import inspect
import io
import json
import queue
import threading
import time
import types

import pytest

import cli.commands.chat as chat_mod
import cli.commands.chat_jsonl as j
from cli.client import AgnesTransportError, RedirectHardStop


class _IdleStdin:
    """A stdin that never reaches EOF, for tests about something else.

    Since the startup phase reads stdin (so a client's `exit`/EOF can abort
    it), handing `run_jsonl` an already-closed stdin would abort startup
    with `reason=eof` before the path under test is reached. The reader is
    a daemon thread, so blocking here costs the test nothing.
    """

    def __init__(self) -> None:
        self._never = threading.Event()

    def readline(self, size: int = -1) -> bytes:
        self._never.wait(10)
        return b""


def _idle_stdin():
    return types.SimpleNamespace(buffer=_IdleStdin())


class TestParseCommand:
    def _ok(self, line: str, seen=None):
        r = j.parse_command(line.encode(), seen if seen is not None else set())
        assert isinstance(r, j.Command), r
        return r

    def _bad(self, raw: bytes, seen=None):
        r = j.parse_command(raw, seen if seen is not None else set())
        assert isinstance(r, j.Rejected), r
        return r

    def test_send_ok(self):
        c = self._ok('{"op":"send","op_id":"a","input":"hi","extra":1}')
        assert c == j.Command("send", "a", {"input": "hi", "interactive": False})

    def test_upload_defaults_kind(self):
        c = self._ok('{"op":"upload","op_id":"u","path":"/tmp/x.csv"}')
        assert c.fields == {"path": "/tmp/x.csv", "kind": "data", "as_table": None}

    def test_precedence_line_too_long_before_json(self):
        raw = b"x" * (j.LIMITS["stdin_line_bytes"] + 1)
        r = self._bad(raw)
        assert (r.reason, r.op_id) == ("line_too_long", None)

    def test_invalid_utf8(self):
        assert self._bad(b'{"op":"send","op_id":"a","input":"\xff"}').reason == "invalid_utf8"

    @pytest.mark.parametrize(
        "raw,reason",
        [
            (b"[1]", "not_json_object"),
            (b"not json", "not_json_object"),
            (b'{"op":"send"}', "missing_op_id"),
            (b'{"op":"send","op_id":""}', "missing_op_id"),
            (b'{"op":"send","op_id":3}', "missing_op_id"),
            (b'{"op":"nope","op_id":"a"}', "unknown_op"),
            (b'{"op":"send","op_id":"a"}', "missing_field"),
            (b'{"op":"send","op_id":"a","input":""}', "invalid_field"),
            (b'{"op":"send","op_id":"a","input":5}', "invalid_field"),
            (b'{"op":"cancel","op_id":"a"}', "missing_field"),
            (b'{"op":"upload","op_id":"a","path":"p","kind":"zip"}', "invalid_field"),
        ],
    )
    def test_reasons(self, raw, reason):
        assert self._bad(raw).reason == reason

    def test_duplicate_op_id_is_uncorrelated_and_names_the_duplicate(self):
        seen = set()
        self._ok('{"op":"history","op_id":"h1"}', seen)
        r = self._bad(b'{"op":"history","op_id":"h1"}', seen)
        assert (r.reason, r.op_id, r.rejected_op_id) == ("duplicate_op_id", None, "h1")

    def test_invalid_command_still_consumes_its_op_id(self):
        seen = set()
        self._bad(b'{"op":"nope","op_id":"z"}', seen)
        assert self._bad(b'{"op":"history","op_id":"z"}', seen).reason == "duplicate_op_id"

    def test_unknown_op_error_is_correlated(self):
        assert self._bad(b'{"op":"nope","op_id":"z"}').op_id == "z"


class TestOpIdBounds:
    """Devin round 3: an `op_id` had no size limit of its own (so each one
    could be nearly a whole 1 MiB line) and every accepted id was retained
    for the process lifetime. Both axes are bounded now: `op_id_bytes` in
    `HELLO.limits`, and a published retention window.
    """

    def test_over_long_op_id_is_rejected_before_it_is_remembered(self):
        seen: set[str] = set()
        long_id = "x" * (j.LIMITS["op_id_bytes"] + 1)
        r = j.parse_command(json.dumps({"op": "history", "op_id": long_id}).encode(), seen)
        assert isinstance(r, j.Rejected)
        assert r.reason == "op_id_too_long" and r.op_id is None and r.rejected_op_id is None
        assert seen == set()  # never retained

    def test_multibyte_op_id_is_measured_in_bytes(self):
        seen: set[str] = set()
        # 'č' is 2 bytes in UTF-8: 64 of them fit a 128-byte cap exactly, 65 do not
        cap = j.LIMITS["op_id_bytes"]
        ok = j.parse_command(json.dumps({"op": "history", "op_id": "č" * (cap // 2)}).encode(), seen)
        assert isinstance(ok, j.Command)
        too_long = j.parse_command(json.dumps({"op": "history", "op_id": "č" * (cap // 2 + 1)}).encode(), set())
        assert isinstance(too_long, j.Rejected) and too_long.reason == "op_id_too_long"

    def test_duplicate_is_still_caught_inside_the_window(self):
        seen = j._SeenOpIds(window=4)
        for i in range(4):
            assert isinstance(
                j.parse_command(json.dumps({"op": "history", "op_id": f"o{i}"}).encode(), seen), j.Command
            )
        dup = j.parse_command(json.dumps({"op": "history", "op_id": "o3"}).encode(), seen)
        assert isinstance(dup, j.Rejected) and dup.reason == "duplicate_op_id"

    def test_memory_is_bounded_to_the_window(self):
        seen = j._SeenOpIds(window=4)
        for i in range(100):
            seen.add(f"o{i}")
        assert len(seen) == 4
        assert "o99" in seen and "o0" not in seen  # oldest forgotten, newest kept

    def test_the_limit_is_published_in_hello(self):
        assert j.hello("test")["limits"]["op_id_bytes"] == j.LIMITS["op_id_bytes"]


class TestOpIdLifetimeIsShared:
    """Devin round 4: the parser forgot an id after the window but the
    coordinator's `consumed`/`finished_ops` never did, so a recycled id was
    admitted by the parser and then silently dropped by the coordinator —
    a `send` with no `EVENT`s, no `TURN_END`, and a session wedged in
    `turn:starting`. One eviction now clears both sides.
    """

    def _feed(self, coord, seen, obj):
        parsed = j.parse_command(json.dumps(obj).encode(), seen)
        if isinstance(parsed, j.Rejected):
            return parsed
        coord.handle(parsed)
        return parsed

    def test_recycled_send_after_the_window_behaves_like_a_fresh_one(self, monkeypatch):
        h = _Harness()
        seen = j._SeenOpIds(window=2, forget=h.coord.forget_op)
        # a complete turn under `t1`
        self._feed(h.coord, seen, {"op": "send", "op_id": "t1", "input": "x"})
        h.coord.turn_headers("t1")
        h.coord.turn_done(
            "t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=0
        )
        assert h.records()[-1]["type"] == "TURN_END" and h.coord.phase == "idle"
        # push `t1` out of the window with two unrelated ops
        monkeypatch.setattr(j, "api_get", lambda *a, **kw: _FakeResp(200, {"state": "active", "messages": []}))
        for i in (1, 2):
            self._feed(h.coord, seen, {"op": "history", "op_id": f"h{i}"})
            h.run_pool()
        assert "t1" not in seen and "t1" not in h.coord.consumed and "t1" not in h.coord.finished_ops
        # the recycled id is a fresh command end to end
        parsed = self._feed(h.coord, seen, {"op": "send", "op_id": "t1", "input": "again"})
        assert isinstance(parsed, j.Command)
        assert h.coord.current_op_id == "t1" and h.coord.phase == "turn:starting"
        h.coord.turn_headers("t1")
        h.coord.turn_done(
            "t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=0
        )
        last = h.records()[-1]
        assert last["type"] == "TURN_END" and last["op_id"] == "t1" and last["outcome"] == "finished"
        assert h.coord.phase == "idle"  # never wedged in turn:starting

    def test_an_id_still_in_use_is_not_forgotten(self, monkeypatch):
        h = _Harness()
        seen = j._SeenOpIds(window=1, forget=h.coord.forget_op)
        self._feed(h.coord, seen, {"op": "send", "op_id": "t1", "input": "x"})  # running, never finished
        self._feed(h.coord, seen, {"op": "cancel", "op_id": "c1", "target_op_id": "t1"})
        assert "t1" in seen  # pinned by the live turn, kept over the window
        dup = self._feed(h.coord, seen, {"op": "send", "op_id": "t1", "input": "y"})
        assert isinstance(dup, j.Rejected) and dup.reason == "duplicate_op_id"

    def test_a_queued_answer_lane_op_pins_its_id(self, monkeypatch):
        """The `approve`/`answer`/`artifacts` lane registers in `outstanding`
        like the pool does, so a card answer still queued (or in flight)
        counts as live state and its id survives the window. Without that,
        the parser would admit a recycled id while this op is still about to
        write its own terminal record under it."""
        h = _Harness()
        seen = j._SeenOpIds(window=1, forget=h.coord.forget_op)
        self._feed(h.coord, seen, {"op": "approve", "op_id": "a1", "request_id": "r", "decision": "allow"})
        assert "a1" in h.coord.outstanding  # queued on the answer lane, deliberately not run
        self._feed(h.coord, seen, {"op": "artifacts", "op_id": "f1"})  # window=1: would evict `a1`
        assert "a1" in seen
        dup = self._feed(h.coord, seen, {"op": "approve", "op_id": "a1", "request_id": "r2", "decision": "deny"})
        assert isinstance(dup, j.Rejected) and dup.reason == "duplicate_op_id"

    def test_a_finished_answer_lane_op_is_forgotten(self, monkeypatch):
        """The other half: once the lane wrote the op's terminal record it is
        no longer live state, so the id is released like any other."""
        h = _Harness()
        seen = j._SeenOpIds(window=1, forget=h.coord.forget_op)
        monkeypatch.setattr(
            j, "api_post", lambda *a, **kw: _FakeResp(202, {"delivered": True, "outcome": "accepted_local"})
        )
        self._feed(h.coord, seen, {"op": "approve", "op_id": "a1", "request_id": "r", "decision": "allow"})
        h.run_answer()
        assert h.records()[-1]["type"] == "OP_RESULT" and "a1" not in h.coord.outstanding
        monkeypatch.setattr(j, "api_get", lambda *a, **kw: _FakeResp(200, {"data": [], "has_more": False}))
        self._feed(h.coord, seen, {"op": "artifacts", "op_id": "f1"})
        h.run_answer()
        assert "a1" not in seen and "a1" not in h.coord.consumed

    def test_a_turn_holding_a_pending_card_pins_its_id(self, monkeypatch):
        """A turn parked on an approval card has written no `TURN_END`, so it
        is still `current_op_id` — the case this branch adds to the existing
        live-turn rule rather than a new one."""
        h = _Harness()
        seen = j._SeenOpIds(window=1, forget=h.coord.forget_op)
        self._feed(h.coord, seen, {"op": "send", "op_id": "t1", "input": "x", "interactive": True})
        h.coord.turn_headers("t1")
        self._feed(h.coord, seen, {"op": "approve", "op_id": "a1", "request_id": "r", "decision": "allow"})
        assert "t1" in seen and h.coord.current_op_id == "t1"
        dup = self._feed(h.coord, seen, {"op": "send", "op_id": "t1", "input": "y"})
        assert isinstance(dup, j.Rejected) and dup.reason == "duplicate_op_id"

    def test_the_real_window_forgets_the_first_id_after_4096_more(self):
        forgotten: list[str] = []
        seen = j._SeenOpIds(forget=lambda op_id: (forgotten.append(op_id), True)[1])
        assert isinstance(j.parse_command(b'{"op":"history","op_id":"first"}', seen), j.Command)
        for i in range(j.OP_ID_WINDOW):
            assert isinstance(
                j.parse_command(json.dumps({"op": "history", "op_id": f"o{i}"}).encode(), seen), j.Command
            )
        assert forgotten == ["first"] and "first" not in seen
        again = j.parse_command(b'{"op":"history","op_id":"first"}', seen)
        assert isinstance(again, j.Command)  # accepted exactly like a fresh id


class TestRecords:
    def test_hello_shape(self):
        h = j.hello("0.90.0")
        assert h["type"] == "HELLO" and h["op_id"] is None and h["protocol"] == 1
        assert h["capabilities"] == j.CAPABILITIES and h["limits"] == j.LIMITS

    def test_serialize_one_line_no_ascii_escape(self):
        b = j.serialize(j.event_record("s", None, {"type": "TEXT_MESSAGE_CONTENT", "delta": "ř\nx"}))
        assert b.endswith(b"\n") and b.count(b"\n") == 1 and "ř".encode() in b

    def test_cap_messages(self):
        big = "x" * (j.LIMITS["message_content_bytes"] + 1)
        msgs = [
            {"id": str(i), "role": "user", "content": "m", "tool_calls": None, "created_at": "t"} for i in range(250)
        ]
        msgs[-1]["content"] = big
        out, truncated = j.cap_messages(msgs)
        assert truncated and len(out) == 200 and out[0]["id"] == "50"
        assert (
            out[-1]["content_truncated"] is True
            and len(out[-1]["content"].encode()) <= j.LIMITS["message_content_bytes"]
        )

    def test_cap_event(self):
        ev = {"type": "TOOL_CALL_END", "result": "y" * (j.LIMITS["event_payload_bytes"] + 10)}
        out, dropped = j.cap_event(ev)
        assert (
            dropped
            and out["type"] == "TOOL_CALL_END"
            and out["truncated"] is True
            and out["bytes"] > j.LIMITS["event_payload_bytes"]
        )


class TestClassifyTurnEnd:
    def c(self, **kw):
        base = {"terminal": None, "admitted": False, "http_error": None, "transport_error": None, "closing": False}
        base.update(kw)
        return j.classify_turn_end(**base)

    def test_finished(self):
        assert self.c(terminal={"type": "RUN_FINISHED"}, admitted=True)[:3] == ("finished", "admitted", "stopped")

    @pytest.mark.parametrize("code", ["cancelled", "idle_timeout", None])
    def test_run_error_is_unknown(self, code):
        ev = {"type": "RUN_ERROR", "message": "m"} | ({"code": code} if code else {})
        out, rs, rem, err = self.c(terminal=ev, admitted=True)
        assert (out, rs, rem) == ("run_error", "admitted", "unknown") and err["message"] == "m"

    def test_409_rejected_not_started(self):
        out, rs, rem, err = self.c(http_error=(409, {"detail": {"code": "turn_in_flight"}}))
        assert (out, rs, rem, err["status"]) == ("http_error", "rejected", "not_started", 409)

    @pytest.mark.parametrize("status", [400, 401, 403, 404, 422, 429])
    def test_other_4xx_rejected(self, status):
        assert self.c(http_error=(status, {}))[:3] == ("http_error", "rejected", "not_started")

    @pytest.mark.parametrize("status", [500, 502, 503, 504])
    def test_5xx_unknown(self, status):
        assert self.c(http_error=(status, "gateway"))[:3] == ("http_error", "unknown", "unknown")

    def test_non_json_body_is_wrapped_as_text(self):
        assert self.c(http_error=(502, "<html>bad</html>"))[3]["body"] == {"text": "<html>bad</html>"}

    def test_transport_before_headers(self):
        exc = AgnesTransportError("boom", hint=None)
        assert self.c(transport_error=exc, admitted=False)[:3] == ("transport_error", "unknown", "unknown")

    def test_transport_after_headers(self):
        exc = AgnesTransportError("boom", hint=None)
        assert self.c(transport_error=exc, admitted=True)[:3] == ("transport_error", "admitted", "unknown")

    def test_truncated(self):
        assert self.c(terminal=None, admitted=True)[:3] == ("truncated", "admitted", "unknown")

    @pytest.mark.parametrize("admitted,expected", [(True, "admitted"), (False, "unknown")])
    def test_closing(self, admitted, expected):
        assert self.c(closing=True, admitted=admitted)[:3] == ("cancelled_locally", expected, "unknown")


def _coord(**kw):
    out = io.BytesIO()
    calls = []

    def fake_turn(coord, op_id, text):
        calls.append(("turn", op_id, text))

    def inline_control(fn):
        fn()

    c = j.Coordinator(output=j.Output(out), session_id="s1", turn_runner=fake_turn, control_runner=inline_control, **kw)
    return c, out, calls


def _records(out: io.BytesIO) -> list[dict]:
    return [json.loads(line) for line in out.getvalue().splitlines()]


class _FakeResp:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class TestCoordinatorSend:
    def test_send_is_admitted_and_starts_turn(self):
        c, _out, calls = _coord()
        c.handle(j.Command("send", "t1", {"input": "hi"}))
        assert calls == [("turn", "t1", "hi")]
        assert c.phase == "turn:starting" and c.current_op_id == "t1"

    def test_second_send_during_turn_is_refused_locally(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.handle(j.Command("send", "t2", {"input": "b"}))
        r = _records(out)
        assert r[-1]["type"] == "CLI_ERROR" and r[-1]["code"] == "turn_in_flight" and r[-1]["op_id"] == "t2"

    def test_full_turn_emits_events_then_turn_end_and_returns_idle(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        assert c.phase == "turn:running"
        c.turn_event("t1", "s:1", {"type": "RUN_STARTED"})
        c.turn_event("t1", None, {"type": "TEXT_MESSAGE_CONTENT", "delta": "x"})
        c.turn_done("t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=0)
        r = _records(out)
        assert [x["type"] for x in r] == ["EVENT", "EVENT", "TURN_END"]
        assert r[0] == {"type": "EVENT", "op_id": "t1", "sse_id": "s:1", "event": {"type": "RUN_STARTED"}}
        assert (
            r[-1]["outcome"] == "finished" and r[-1]["stream_complete"] is True and r[-1]["remote_state"] == "stopped"
        )
        assert c.phase == "idle" and c.uncertain_op_id is None

    def test_dropped_records_flag_stream_incomplete(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        c.turn_done("t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=2)
        te = _records(out)[-1]
        assert te["stream_complete"] is False and te["dropped_records"] == 2

    def test_unknown_remote_state_marks_uncertain_and_blocks_send(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        c.turn_done(
            "t1",
            terminal={"type": "RUN_ERROR", "message": "x", "code": "idle_timeout"},
            http_error=None,
            transport_error=None,
            dropped_records=0,
        )
        assert c.uncertain_op_id == "t1"
        c.handle(j.Command("send", "t2", {"input": "b"}))
        r = _records(out)[-1]
        assert r["code"] == "session_uncertain" and r["uncertain_op_id"] == "t1"

    def test_409_is_rejected_not_uncertain(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_done(
            "t1",
            terminal=None,
            http_error=(409, {"detail": {"code": "turn_in_flight"}}),
            transport_error=None,
            dropped_records=0,
        )
        te = _records(out)[-1]
        assert (te["outcome"], te["request_state"], te["remote_state"]) == ("http_error", "rejected", "not_started")
        assert c.uncertain_op_id is None and c.phase == "idle"

    def test_archived_session_refuses_send(self):
        c, out, calls = _coord(archived=True)
        c.handle(j.Command("send", "t1", {"input": "a"}))
        assert calls == [] and _records(out)[-1]["code"] == "session_archived"

    def test_late_worker_callbacks_are_ignored(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        c.turn_done("t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=0)
        n = len(_records(out))
        c.turn_event("t1", None, {"type": "RUN_STARTED"})
        c.turn_done("t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=0)
        assert len(_records(out)) == n


class TestCoordinatorCancel:
    def _running(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        return c, out

    def test_cancel_running_turn_calls_server_and_acks(self, monkeypatch):
        c, out = self._running()
        posted = []
        monkeypatch.setattr(j, "api_post", lambda path, **kw: posted.append(path) or _FakeResp(202))
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        assert posted == ["/api/v1/sessions/s1/cancel"]
        r = _records(out)[-1]
        assert (
            r["type"] == "OP_RESULT" and r["op_id"] == "c1" and r["result"] == {"request_sent": True, "applied": None}
        )

    def test_second_cancel_for_same_turn_is_cancel_pending(self, monkeypatch):
        c, out = self._running()
        monkeypatch.setattr(j, "api_post", lambda path, **kw: _FakeResp(202))
        # make control_runner defer so the first cancel stays pending
        deferred = []
        c.control_runner = lambda fn: deferred.append(fn)
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        c.handle(j.Command("cancel", "c2", {"target_op_id": "t1"}))
        assert _records(out)[-1]["code"] == "cancel_pending"
        c.turn_done(
            "t1",
            terminal={"type": "RUN_ERROR", "code": "cancelled", "message": "cancelled"},
            http_error=None,
            transport_error=None,
            dropped_records=0,
        )
        c.handle(j.Command("send", "t2", {"input": "b"}))
        assert _records(out)[-1]["code"] == "cancel_pending"  # pending cancel gates admission
        deferred[0]()  # control worker runs now
        assert any(r["type"] == "OP_RESULT" and r["op_id"] == "c1" for r in _records(out))

    def test_latched_cancel_dispatches_after_headers(self, monkeypatch):
        c, _out, _ = _coord()
        posted = []
        monkeypatch.setattr(j, "api_post", lambda path, **kw: posted.append(path) or _FakeResp(202))
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        assert posted == []
        c.turn_headers("t1")
        assert posted == ["/api/v1/sessions/s1/cancel"]

    def test_latched_cancel_resolves_when_turn_fails_before_headers(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        c.turn_done("t1", terminal=None, http_error=(503, {}), transport_error=None, dropped_records=0)
        rs = [r for r in _records(out) if r["op_id"] == "c1"]
        assert len(rs) == 1 and rs[0]["result"] == {"request_sent": False, "applied": None}

    def test_latched_cancel_on_rejected_send_says_applied_false(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        c.turn_done("t1", terminal=None, http_error=(404, {}), transport_error=None, dropped_records=0)
        rs = [r for r in _records(out) if r["op_id"] == "c1"]
        assert rs[0]["result"] == {"request_sent": False, "applied": False}

    @pytest.mark.parametrize(
        "finish",
        [
            {"terminal": {"type": "RUN_FINISHED"}, "http_error": None},
            {"terminal": None, "http_error": (409, {})},
        ],
    )
    def test_finished_or_rejected_turn_is_stale_target_and_no_server_call(self, monkeypatch, finish):
        c, out = self._running()
        posted = []
        monkeypatch.setattr(j, "api_post", lambda path, **kw: posted.append(path) or _FakeResp(202))
        c.turn_done("t1", transport_error=None, dropped_records=0, **finish)
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        assert posted == [] and _records(out)[-1]["code"] == "stale_target"

    def test_cancel_of_uncertain_turn_clears_flag(self, monkeypatch):
        c, out = self._running()
        monkeypatch.setattr(j, "api_post", lambda path, **kw: _FakeResp(202))
        c.turn_done(
            "t1",
            terminal={"type": "RUN_ERROR", "message": "m"},
            http_error=None,
            transport_error=None,
            dropped_records=0,
        )
        assert c.uncertain_op_id == "t1"
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        assert c.uncertain_op_id is None and _records(out)[-1]["result"] == {"request_sent": True, "applied": None}

    def test_delayed_cancel_revalidates_generation_before_dispatch(self, monkeypatch):
        c, out = self._running()
        posted = []
        monkeypatch.setattr(j, "api_post", lambda path, **kw: posted.append(path) or _FakeResp(202))
        deferred = []
        c.control_runner = lambda fn: deferred.append(fn)
        c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        c.turn_done("t1", terminal={"type": "RUN_FINISHED"}, http_error=None, transport_error=None, dropped_records=0)
        deferred[0]()
        assert posted == []
        assert next(r for r in _records(out) if r["op_id"] == "c1")["code"] == "stale_target"

    def test_dispatch_cancel_resolves_pending_slot_on_base_exception(self, monkeypatch):
        # `api_post` only translates `httpx.HTTPError` into `AgnesTransportError`;
        # a `RedirectHardStop`-style `BaseException` from the shared client's
        # response hook must still resolve the pending-cancel slot before it
        # propagates, or the session wedges (every later send/cancel refused
        # `cancel_pending` forever, with no terminal record for this cancel).
        class _Stop(BaseException):
            pass

        c, out = self._running()

        def boom(path, **kw):
            raise _Stop("stop")

        monkeypatch.setattr(j, "api_post", boom)
        with pytest.raises(_Stop):
            c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        rs = [r for r in _records(out) if r["op_id"] == "c1"]
        assert len(rs) == 1
        assert rs[0]["type"] == "CLI_ERROR" and rs[0]["code"] == "transport_error" and rs[0]["reason"] == "internal"
        assert c.pending_cancel["resolved"] is True


class TestRunTurn:
    def _start(self):
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "x"}))
        return c, out

    def test_headers_caps_drops_and_stops_after_terminal(self, monkeypatch):
        c, out = self._start()
        closed = []

        def fake_iter(session_id, text, *, with_ids, interactive=False, on_headers):
            on_headers()
            assert c.phase == "turn:running"
            try:
                yield {"id": "1", "event": "not-a-dict"}
                yield {"id": "2", "event": {"no": "type"}}
                big = {"type": "TOOL_CALL_END", "result": "y" * (j.LIMITS["event_payload_bytes"] + 10)}
                yield {"id": "3", "event": big}
                yield {"id": "4", "event": {"type": "RUN_FINISHED"}}
                yield {"id": "5", "event": {"type": "TEXT_MESSAGE_CONTENT", "delta": "never"}}
            finally:
                closed.append(True)

        monkeypatch.setattr(chat_mod, "_iter_turn_events", fake_iter)
        j.run_turn(c, "t1", "x")
        r = _records(out)
        assert [x["type"] for x in r] == ["EVENT", "EVENT", "TURN_END"]
        assert r[0]["event"] == {"type": "TOOL_CALL_END", "truncated": True, "bytes": r[0]["event"]["bytes"]}
        assert r[1]["event"] == {"type": "RUN_FINISHED"}
        te = r[-1]
        assert te["dropped_records"] == 3 and te["stream_complete"] is False
        assert te["outcome"] == "finished"
        assert closed == [True]  # the generator was closed, not merely exhausted
        assert c.phase == "idle"

    def test_malformed_marker_item_is_dropped_and_counted(self, monkeypatch):
        # `api_post_sse(with_ids=True)` yields `{"id": ..., "event": None,
        # "malformed": True}` for a `data:` payload that failed to parse as
        # JSON at all (rather than silently skipping it) — `run_turn` must
        # count that into `dropped_records` too, not just wrongly-shaped
        # but parseable events.
        c, out = self._start()

        def fake_iter(session_id, text, *, with_ids, interactive=False, on_headers):
            on_headers()
            yield {"id": "1", "event": None, "malformed": True}
            yield {"id": "2", "event": {"type": "RUN_FINISHED"}}

        monkeypatch.setattr(chat_mod, "_iter_turn_events", fake_iter)
        j.run_turn(c, "t1", "x")
        r = _records(out)
        assert [x["type"] for x in r] == ["EVENT", "TURN_END"]
        te = r[-1]
        assert te["dropped_records"] == 1 and te["stream_complete"] is False
        assert te["outcome"] == "finished"

    def test_http_error_before_headers(self, monkeypatch):
        c, out = self._start()

        def fake_iter(session_id, text, *, with_ids, interactive=False, on_headers):
            raise j.ApiSseError(503, {"detail": "unavailable"})

        monkeypatch.setattr(chat_mod, "_iter_turn_events", fake_iter)
        j.run_turn(c, "t1", "x")
        te = _records(out)[-1]
        assert (te["outcome"], te["request_state"], te["remote_state"]) == ("http_error", "unknown", "unknown")
        assert te["error"]["status"] == 503

    def test_transport_error_after_headers(self, monkeypatch):
        c, out = self._start()

        def fake_iter(session_id, text, *, with_ids, interactive=False, on_headers):
            on_headers()
            raise AgnesTransportError("boom")
            yield  # pragma: no cover - unreachable, keeps this a generator function

        monkeypatch.setattr(chat_mod, "_iter_turn_events", fake_iter)
        j.run_turn(c, "t1", "x")
        te = _records(out)[-1]
        assert (te["outcome"], te["request_state"], te["remote_state"]) == ("transport_error", "admitted", "unknown")

    def test_other_exception_goes_to_fatal_from_worker_not_turn_done(self, monkeypatch):
        c, out = self._start()
        calls = []
        c.fatal_from_worker = lambda exc: calls.append(exc)

        def fake_iter(session_id, text, *, with_ids, interactive=False, on_headers):
            on_headers()
            raise RuntimeError("boom")
            yield  # pragma: no cover - unreachable, keeps this a generator function

        monkeypatch.setattr(chat_mod, "_iter_turn_events", fake_iter)
        j.run_turn(c, "t1", "x")
        assert len(calls) == 1 and isinstance(calls[0], RuntimeError)
        assert _records(out) == []  # no TURN_END was ever written


class _Harness:
    """Coordinator with recording fakes for pool, control, answer, hard_exit."""

    def __init__(self, **kw):
        self.out = io.BytesIO()
        self.pool: list = []
        self.control: list = []
        self.answer: list = []
        self.exits: list[int] = []
        self.coord = j.Coordinator(
            output=j.Output(self.out),
            session_id="s1",
            turn_runner=lambda c, op_id, text: None,
            control_runner=lambda fn: self.control.append(fn),
            pool_runner=lambda fn: (self.pool.append(fn) or True) if len(self.pool) < j.POOL_QUEUE_MAX else False,
            answer_runner=lambda fn: (
                (self.answer.append(fn) or True) if len(self.answer) < j.ANSWER_QUEUE_MAX else False
            ),
            hard_exit=lambda code: self.exits.append(code),
            cli_version="test",
            **kw,
        )

    def records(self):
        return _records(self.out)

    def run_pool(self):
        while self.pool:
            self.pool.pop(0)()

    def run_control(self):
        while self.control:
            self.control.pop(0)()

    def run_answer(self):
        while self.answer:
            self.answer.pop(0)()


class TestHistoryAndUpload:
    def test_history_returns_capped_messages_and_does_not_clear_uncertain(self, monkeypatch):
        h = _Harness()
        h.coord.uncertain_op_id = "t0"
        body = {
            "session_id": "s1",
            "agent_id": "a1",
            "state": "active",
            "messages": [{"id": "1", "role": "user", "content": "x", "tool_calls": None, "created_at": "t"}],
        }
        monkeypatch.setattr(j, "api_get", lambda path, **kw: _FakeResp(200, body))
        h.coord.handle(j.Command("history", "h1", {}))
        h.run_pool()
        r = h.records()[-1]
        assert r["type"] == "OP_RESULT" and r["op"] == "history"
        assert r["result"] == {
            "state": "active",
            "agent_id": "a1",
            "messages": body["messages"],
            "history_truncated": False,
        }
        assert h.coord.uncertain_op_id == "t0"

    def test_history_http_error(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_get", lambda path, **kw: _FakeResp(404, {"detail": {"code": "session_not_found"}}))
        h.coord.handle(j.Command("history", "h1", {}))
        h.run_pool()
        r = h.records()[-1]
        assert r["code"] == "http_error" and r["status"] == 404

    def test_upload_missing_file_is_upload_failed_without_network(self, monkeypatch, tmp_path):
        h = _Harness()
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: pytest.fail("no network expected"))
        h.coord.handle(
            j.Command("upload", "u1", {"path": str(tmp_path / "nope.csv"), "kind": "data", "as_table": None})
        )
        h.run_pool()
        assert h.records()[-1]["code"] == "upload_failed"

    def test_upload_posts_multipart_and_returns_body(self, monkeypatch, tmp_path):
        f = tmp_path / "d.csv"
        f.write_text("a,b\n1,2\n")
        seen = {}

        def fake_post(path, **kw):
            seen.update(path=path, data=kw["data"], filename=kw["files"]["file"][0])
            return _FakeResp(200, {"ok": True, "table": "t"})

        monkeypatch.setattr(j, "api_post", fake_post)
        h = _Harness()
        h.coord.handle(j.Command("upload", "u1", {"path": str(f), "kind": "data", "as_table": "t"}))
        h.run_pool()
        assert seen == {
            "path": "/api/chat/uploads",
            "data": {"kind": "data", "chat_id": "s1", "register_as_table": "true", "table_name": "t"},
            "filename": "d.csv",
        }
        assert h.records()[-1]["result"] == {"ok": True, "table": "t"}

    def test_pool_queue_full(self):
        h = _Harness()
        for i in range(j.POOL_QUEUE_MAX + 1):
            h.coord.handle(j.Command("history", f"h{i}", {}))
        assert h.records()[-1]["reason"] == "queue_full"

    def test_late_pool_result_after_shutdown_is_discarded(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(
            j, "api_get", lambda path, **kw: _FakeResp(200, {"state": "active", "agent_id": "a", "messages": []})
        )
        h.coord.handle(j.Command("history", "h1", {}))
        h.coord.shutdown("exit", 0)
        n = len(h.records())
        h.run_pool()
        assert len(h.records()) == n
        assert next(r for r in h.records() if r["op_id"] == "h1") == {
            "type": "CLI_ERROR",
            "op_id": "h1",
            "op": "history",
            "code": "transport_error",
            "reason": "closing",
            "message": "shutting down",
            "side_effects": "possible",
        }


_APPROVE_ANSWER_ARTIFACTS_CASES = [
    ("approve", {"request_id": "r", "decision": "allow"}),
    ("answer", {"request_id": "r", "answers": {"Q": "A"}, "dismissed": False}),
    ("artifacts", {}),
]


class TestApproveAnswerArtifacts:
    """Fix-round-1 (task-9 review, Finding 2): coordinator invariants for the
    answer lane (`approve`/`answer`/`artifacts`), mirroring the equivalent
    `history`/`upload` tests above, plus the previously-untested
    `_run_answer`/`_run_artifacts` branches the review named (transport
    error, non-dict body, every distinguished status).
    """

    def test_approve_posts_decision_and_result_carries_reason_when_present(self, monkeypatch):
        h = _Harness()
        seen = {}

        def fake_post(path, **kw):
            seen.update(path=path, json=kw["json"])
            return _FakeResp(202, {"delivered": False, "outcome": "failed", "reason": "unknown_request"})

        monkeypatch.setattr(j, "api_post", fake_post)
        h.coord.handle(j.Command("approve", "a1", {"request_id": "appr-1", "decision": "allow"}))
        h.run_answer()
        assert seen == {"path": "/api/v1/sessions/s1/approvals/appr-1", "json": {"decision": "allow"}}
        r = h.records()[-1]
        assert r["type"] == "OP_RESULT" and r["op"] == "approve"
        assert r["result"] == {"delivered": False, "outcome": "failed", "reason": "unknown_request"}

    def test_approve_result_omits_reason_when_absent(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(
            j, "api_post", lambda *a, **kw: _FakeResp(202, {"delivered": True, "outcome": "accepted_local"})
        )
        h.coord.handle(j.Command("approve", "a1", {"request_id": "appr-1", "decision": "allow"}))
        h.run_answer()
        assert h.records()[-1]["result"] == {"delivered": True, "outcome": "accepted_local"}

    def test_answer_posts_answers_payload(self, monkeypatch):
        h = _Harness()
        seen = {}

        def fake_post(path, **kw):
            seen.update(path=path, json=kw["json"])
            return _FakeResp(202, {"delivered": True, "outcome": "accepted_local"})

        monkeypatch.setattr(j, "api_post", fake_post)
        h.coord.handle(j.Command("answer", "q1", {"request_id": "ques-1", "answers": {"Q": "A"}, "dismissed": False}))
        h.run_answer()
        assert seen == {"path": "/api/v1/sessions/s1/questions/ques-1", "json": {"answers": {"Q": "A"}}}

    def test_answer_dismissed_posts_dismissed_payload(self, monkeypatch):
        h = _Harness()
        seen = {}

        def fake_post(path, **kw):
            seen.update(json=kw["json"])
            return _FakeResp(202, {"delivered": True, "outcome": "accepted_local"})

        monkeypatch.setattr(j, "api_post", fake_post)
        h.coord.handle(j.Command("answer", "q1", {"request_id": "ques-1", "answers": None, "dismissed": True}))
        h.run_answer()
        assert seen == {"json": {"dismissed": True}}

    @pytest.mark.parametrize("status", [400, 404, 409, 500])
    def test_approve_http_error_every_distinguished_status(self, monkeypatch, status):
        h = _Harness()
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: _FakeResp(status, {"detail": {"code": "x"}}))
        h.coord.handle(j.Command("approve", "a1", {"request_id": "r", "decision": "allow"}))
        h.run_answer()
        r = h.records()[-1]
        assert r["code"] == "http_error" and r["status"] == status

    def test_approve_transport_error(self, monkeypatch):
        h = _Harness()

        def fake_post(*a, **kw):
            raise AgnesTransportError("boom")

        monkeypatch.setattr(j, "api_post", fake_post)
        h.coord.handle(j.Command("approve", "a1", {"request_id": "r", "decision": "allow"}))
        h.run_answer()
        r = h.records()[-1]
        # NO `reason`, exactly as every other lane answers a plain transport
        # failure: `deadline` would tell a client the opposite of what
        # happened — "may still be running" instead of "this attempt is over".
        assert r["code"] == "transport_error" and "reason" not in r and r["side_effects"] == "possible"

    def test_approve_non_dict_body_is_http_error(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: _FakeResp(202, ["not", "a", "dict"]))
        h.coord.handle(j.Command("approve", "a1", {"request_id": "r", "decision": "allow"}))
        h.run_answer()
        r = h.records()[-1]
        assert r["code"] == "http_error" and "not a JSON object" in r["message"]

    @pytest.mark.parametrize(
        "body",
        [
            {"outcome": "accepted_local"},  # missing delivered
            {"delivered": True},  # missing outcome
            {"delivered": "yes", "outcome": "accepted_local"},  # delivered wrong type
            {"delivered": True, "outcome": 1},  # outcome wrong type
        ],
    )
    def test_approve_malformed_body_is_malformed_response_not_a_defaulted_projection(self, monkeypatch, body):
        """Final review Important 6 / task-9 Minor 6 ruling: a malformed
        approve/answer body must never be silently re-projected with invented
        defaults (`bool(None) == False`, `None` for a missing outcome) — it
        is a distinguishable `CLI_ERROR reason="malformed_response"`."""
        h = _Harness()
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: _FakeResp(202, body))
        h.coord.handle(j.Command("approve", "a1", {"request_id": "r", "decision": "allow"}))
        h.run_answer()
        r = h.records()[-1]
        assert r["type"] == "CLI_ERROR"
        assert r["code"] == "http_error"
        assert r["reason"] == "malformed_response"

    def test_answer_transport_error(self, monkeypatch):
        h = _Harness()

        def fake_post(*a, **kw):
            raise AgnesTransportError("boom")

        monkeypatch.setattr(j, "api_post", fake_post)
        h.coord.handle(j.Command("answer", "q1", {"request_id": "r", "answers": {"Q": "A"}, "dismissed": False}))
        h.run_answer()
        r = h.records()[-1]
        assert r["code"] == "transport_error" and "reason" not in r

    def test_answer_unknown_request_reason_reaches_the_client(self, monkeypatch):
        """Devin review round 2: an engine question id the handle no longer
        holds comes back as `failed`/`unknown_request` instead of a hollow
        `accepted_local`, and the op must carry that verbatim — it is the
        client's only signal for "this card is gone, do not re-answer"."""
        h = _Harness()
        monkeypatch.setattr(
            j,
            "api_post",
            lambda *a, **kw: _FakeResp(202, {"delivered": False, "outcome": "failed", "reason": "unknown_request"}),
        )
        h.coord.handle(
            j.Command("answer", "q1", {"request_id": "ques-gone", "answers": {"Q": "A"}, "dismissed": False})
        )
        h.run_answer()
        r = h.records()[-1]
        assert r["type"] == "OP_RESULT" and r["op"] == "answer"
        assert r["result"] == {"delivered": False, "outcome": "failed", "reason": "unknown_request"}

    def test_artifacts_returns_envelope(self, monkeypatch):
        h = _Harness()
        body = {"data": [{"id": "ar1"}], "has_more": True, "next_cursor": "c2"}
        monkeypatch.setattr(j, "api_get", lambda path, **kw: _FakeResp(200, body))
        h.coord.handle(j.Command("artifacts", "f1", {}))
        h.run_answer()
        r = h.records()[-1]
        assert r["type"] == "OP_RESULT" and r["op"] == "artifacts"
        assert r["result"] == body

    def test_artifacts_transport_error(self, monkeypatch):
        h = _Harness()

        def fake_get(*a, **kw):
            raise AgnesTransportError("boom")

        monkeypatch.setattr(j, "api_get", fake_get)
        h.coord.handle(j.Command("artifacts", "f1", {}))
        h.run_answer()
        r = h.records()[-1]
        assert r["code"] == "transport_error" and "reason" not in r

    def test_artifacts_non_dict_body_is_http_error(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_get", lambda path, **kw: _FakeResp(200, "oops"))
        h.coord.handle(j.Command("artifacts", "f1", {}))
        h.run_answer()
        r = h.records()[-1]
        assert r["code"] == "http_error" and "not a JSON object" in r["message"]

    @pytest.mark.parametrize(
        "body",
        [
            {"has_more": False, "next_cursor": None},  # missing data
            {"data": [], "next_cursor": None},  # missing has_more
            {"data": "not-a-list", "has_more": False, "next_cursor": None},  # data wrong type
            {"data": [], "has_more": "no", "next_cursor": None},  # has_more wrong type
            {"data": [], "has_more": False, "next_cursor": 5},  # next_cursor wrong type
        ],
    )
    def test_artifacts_malformed_body_is_malformed_response_not_a_defaulted_projection(self, monkeypatch, body):
        """Same ruling as approve/answer above, applied to the `artifacts`
        pass-through: an invented `[]`/`False` default for a missing field
        would silently tell the client "no artifacts yet" instead of "the
        server sent something this client cannot parse"."""
        h = _Harness()
        monkeypatch.setattr(j, "api_get", lambda path, **kw: _FakeResp(200, body))
        h.coord.handle(j.Command("artifacts", "f1", {}))
        h.run_answer()
        r = h.records()[-1]
        assert r["type"] == "CLI_ERROR"
        assert r["code"] == "http_error"
        assert r["reason"] == "malformed_response"

    @pytest.mark.parametrize("status", [404, 500])
    def test_artifacts_http_error_every_distinguished_status(self, monkeypatch, status):
        h = _Harness()
        monkeypatch.setattr(j, "api_get", lambda path, **kw: _FakeResp(status, {"detail": "x"}))
        h.coord.handle(j.Command("artifacts", "f1", {}))
        h.run_answer()
        r = h.records()[-1]
        assert r["code"] == "http_error" and r["status"] == status

    # ---- coordinator invariants: outstanding claim, closing guard, nothing after CLI_EXIT

    @pytest.mark.parametrize("op,fields", _APPROVE_ANSWER_ARTIFACTS_CASES)
    def test_op_is_claimed_in_outstanding_before_dispatch(self, op, fields):
        h = _Harness()
        h.coord.handle(j.Command(op, "x1", fields))
        assert h.coord.outstanding == {"x1": op}

    @pytest.mark.parametrize("op,fields", _APPROVE_ANSWER_ARTIFACTS_CASES)
    def test_shutdown_claims_a_queued_op_and_writes_its_terminal_record(self, monkeypatch, op, fields):
        h = _Harness()
        monkeypatch.setattr(
            j, "api_post", lambda *a, **kw: _FakeResp(202, {"delivered": True, "outcome": "accepted_local"})
        )
        monkeypatch.setattr(
            j, "api_get", lambda *a, **kw: _FakeResp(200, {"data": [], "has_more": False, "next_cursor": None})
        )
        h.coord.handle(j.Command(op, "x1", fields))
        h.coord.shutdown("exit", 0)
        r = next(r for r in h.records() if r["op_id"] == "x1")
        assert r["type"] == "CLI_ERROR" and r["code"] == "transport_error" and r["reason"] == "closing"
        n = len(h.records())
        h.run_answer()  # a late job racing shutdown must emit nothing further
        assert len(h.records()) == n

    @pytest.mark.parametrize("op,fields", _APPROVE_ANSWER_ARTIFACTS_CASES)
    def test_op_while_closing_emits_nothing(self, op, fields):
        h = _Harness()
        h.coord.phase = "closing"
        h.coord.handle(j.Command(op, "x1", fields))
        assert h.records() == [] and h.coord.outstanding == {}

    @pytest.mark.parametrize("op,fields", _APPROVE_ANSWER_ARTIFACTS_CASES)
    def test_op_after_exit_is_a_noop(self, op, fields):
        h = _Harness()
        h.coord.exited = True
        h.coord.handle(j.Command(op, "x1", fields))
        assert h.records() == []

    def test_answer_lane_queue_full_is_reported_as_busy(self):
        h = _Harness()
        for i in range(j.ANSWER_QUEUE_MAX + 1):
            h.coord.handle(j.Command("approve", f"a{i}", {"request_id": "r", "decision": "allow"}))
        assert h.records()[-1]["reason"] == "busy"

    def test_answer_lane_unavailable_is_a_distinct_reason_from_busy(self):
        """`answer_runner=None` (never wired) refuses outright with its own
        `reason="unavailable"` — distinct from the lane's `busy` overflow
        reason (final review Minor 12). A client retrying `busy` forever
        would never learn the lane simply does not exist."""
        out = io.BytesIO()
        coord = j.Coordinator(
            output=j.Output(out),
            session_id="s1",
            turn_runner=lambda c, op_id, text: None,
            control_runner=lambda fn: None,
            answer_runner=None,
            cli_version="test",
        )
        coord.handle(j.Command("approve", "a1", {"request_id": "r", "decision": "allow"}))
        assert _records(out)[-1]["reason"] == "unavailable"


class TestEnvFloat:
    """Devin round 3: `nan`/`inf` parse as floats, so the old `ValueError`
    fallback let them through — and `Thread.join(nan)` raises, turning a
    misconfigured deadline into `FATAL internal` on the first operation.
    """

    @pytest.mark.parametrize("raw", ["nan", "NaN", "inf", "-inf", "Infinity", "0", "-5", "abc", ""])
    def test_rejected_values_fall_back_to_the_default(self, monkeypatch, raw):
        monkeypatch.setenv("AGNES_CHAT_JSONL_TEST_DEADLINE_S", raw)
        assert j._env_float("TEST_DEADLINE_S", 7.5) == 7.5

    @pytest.mark.parametrize("raw,expected", [("0.5", 0.5), ("60", 60.0), ("1e3", 1000.0)])
    def test_finite_positive_values_are_used(self, monkeypatch, raw, expected):
        monkeypatch.setenv("AGNES_CHAT_JSONL_TEST_DEADLINE_S", raw)
        assert j._env_float("TEST_DEADLINE_S", 7.5) == expected

    def test_unset_is_the_default(self, monkeypatch):
        monkeypatch.delenv("AGNES_CHAT_JSONL_TEST_DEADLINE_S", raising=False)
        assert j._env_float("TEST_DEADLINE_S", 7.5) == 7.5


class TestAbandonedCallCancellation:
    """Devin round 3: an expired call used to be abandoned outright — its
    thread, socket and (for `upload`) open file stayed alive, one per
    command, until the server finally answered. The deadline now cancels
    the underlying request by closing that call's own httpx client, and a
    bounded registry refuses new work if threads survive even that.
    """

    def test_expired_call_cancels_and_its_thread_terminates(self):
        blocked = threading.Event()
        entered = threading.Event()
        threads: list[threading.Thread] = []

        def fn():
            entered.set()
            threads.append(threading.current_thread())
            assert blocked.wait(5), "cancel never released the call"
            raise RuntimeError("connection closed")  # what a closed client does to a blocked request

        status, _value, _exc = j._call_with_deadline(fn, 0.05, cancel=blocked.set)
        assert status == j.CALL_DEADLINE
        assert entered.is_set()
        threads[0].join(timeout=2)
        assert not threads[0].is_alive()  # unwound, not leaked
        assert j._ABANDONED_CALLS.live() == 0  # nothing left registered

    def test_uncancellable_call_is_registered_and_later_refused(self, monkeypatch):
        registry = j._AbandonedCalls(2)
        monkeypatch.setattr(j, "_ABANDONED_CALLS", registry)
        monkeypatch.setattr(j, "ABANDON_GRACE_S", 0.01)
        stuck = threading.Event()
        try:
            for _ in range(2):
                assert j._call_with_deadline(lambda: stuck.wait(5), 0.01)[0] == j.CALL_DEADLINE
            assert registry.live() == 2
            # at capacity: the next call is refused outright, nothing dispatched
            dispatched = []
            status, _v, _e = j._call_with_deadline(lambda: dispatched.append(1), 0.5)
            assert status == j.CALL_REFUSED and dispatched == []
        finally:
            stuck.set()

    def test_capacity_returns_when_the_threads_finally_exit(self, monkeypatch):
        registry = j._AbandonedCalls(1)
        monkeypatch.setattr(j, "_ABANDONED_CALLS", registry)
        monkeypatch.setattr(j, "ABANDON_GRACE_S", 0.01)
        stuck = threading.Event()
        assert j._call_with_deadline(lambda: stuck.wait(5), 0.01)[0] == j.CALL_DEADLINE
        assert registry.at_capacity() is True
        stuck.set()
        deadline = time.monotonic() + 2
        while registry.at_capacity() and time.monotonic() < deadline:
            pass
        assert registry.at_capacity() is False
        assert j._call_with_deadline(lambda: "done", 1.0) == (j.CALL_OK, "done", None)

    def test_history_deadline_closes_the_calls_own_client(self, monkeypatch):
        """The wiring: `api_*` hands the call's client to `on_client`, and the
        expiry closes exactly that client."""
        closed = threading.Event()
        released = threading.Event()

        class FakeClient:
            def close(self):
                closed.set()
                released.set()

        def fake_get(path, **kw):
            kw["on_client"](FakeClient())
            assert released.wait(5), "the deadline never closed the client"
            raise AgnesTransportError("closed")

        monkeypatch.setattr(j, "api_get", fake_get)
        monkeypatch.setattr(j, "HISTORY_DEADLINE_S", 0.05)
        h = _Harness()
        h.coord.handle(j.Command("history", "h1", {}))
        h.run_pool()
        assert closed.is_set()
        assert h.records()[-1]["reason"] == "deadline"

    def test_refused_call_is_a_typed_error_per_lane(self, monkeypatch, tmp_path):
        monkeypatch.setattr(j, "_ABANDONED_CALLS", j._AbandonedCalls(0))  # always at capacity
        monkeypatch.setattr(j, "api_get", lambda *a, **kw: pytest.fail("nothing may be dispatched"))
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: pytest.fail("nothing may be dispatched"))
        h = _Harness()
        h.coord.handle(j.Command("history", "h1", {}))
        h.run_pool()
        r = h.records()[-1]
        assert r["code"] == "transport_error" and r["reason"] == "abandoned_backlog"
        f = tmp_path / "d.csv"
        f.write_text("x\n")
        h.coord.handle(j.Command("upload", "u1", {"path": str(f), "kind": "data", "as_table": None}))
        h.run_pool()
        assert h.records()[-1]["reason"] == "abandoned_backlog"


class TestOperationDeadlines:
    """Devin re-review: `cancel`, `history` and `delete` publish wall-clock
    deadlines but only passed httpx a scalar timeout — an inactivity budget
    every response byte resets. A trickling response left a cancel pending
    (and every later `send` refused `cancel_pending`), a pool thread busy,
    or a `delete` that never ended the process. All three now go through the
    same `_call_with_deadline` wrapper `upload` uses.
    """

    @staticmethod
    def _crawling(started, release, result=None):
        def call(*_a, **_kw):
            started.set()
            assert release.wait(5), "the abandoned request was never released"
            return result if result is not None else _FakeResp(200, {})

        return call

    def test_cancel_deadline_resolves_the_pending_slot_and_frees_later_sends(self, monkeypatch):
        started, release = threading.Event(), threading.Event()
        monkeypatch.setattr(j, "api_post", self._crawling(started, release, _FakeResp(202)))
        monkeypatch.setattr(j, "CANCEL_DEADLINE_S", 0.05)
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "a"}))
        c.turn_headers("t1")
        try:
            c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))  # inline control runner
            assert started.is_set()
            r = _records(out)[-1]
            assert r["type"] == "CLI_ERROR" and r["op"] == "cancel" and r["op_id"] == "c1"
            assert r["code"] == "transport_error" and r["reason"] == "deadline" and r["side_effects"] == "possible"
            assert c.pending_cancel["resolved"] is True  # a later send is no longer refused cancel_pending
        finally:
            release.set()

    def test_history_deadline_frees_the_pool_thread(self, monkeypatch):
        started, release = threading.Event(), threading.Event()
        monkeypatch.setattr(j, "api_get", self._crawling(started, release))
        monkeypatch.setattr(j, "HISTORY_DEADLINE_S", 0.05)
        h = _Harness()
        h.coord.handle(j.Command("history", "h1", {}))
        try:
            h.run_pool()  # returns because the deadline ended it, not the response
            assert started.is_set()
            r = h.records()[-1]
            assert r["type"] == "CLI_ERROR" and r["op"] == "history" and r["op_id"] == "h1"
            assert r["code"] == "transport_error" and r["reason"] == "deadline" and r["side_effects"] == "possible"
            assert "h1" not in h.coord.outstanding
        finally:
            release.set()

    def test_delete_deadline_still_ends_the_process_unconfirmed(self, monkeypatch):
        started, release = threading.Event(), threading.Event()
        monkeypatch.setattr(j, "api_delete", self._crawling(started, release, _FakeResp(204)))
        monkeypatch.setattr(j, "DELETE_DEADLINE_S", 0.05)
        h = _Harness()
        h.coord.handle(j.Command("delete", "d1", {}))
        try:
            h.run_control()
            assert started.is_set()
            recs = h.records()
            result = recs[-2]
            assert result["type"] == "OP_RESULT" and result["op"] == "delete"
            assert result["result"]["confirmed"] is False
            assert "deadline" in result["result"]["error"]["message"]
            assert recs[-1]["type"] == "CLI_EXIT" and recs[-1]["reason"] == "deleted" and recs[-1]["exit_code"] == 1
            assert h.exits == [1]
        finally:
            release.set()


class TestCardParkedTurnShutdown:
    """A turn parked on an approval/question card is still the in-flight turn,
    so the shutdown path must tell the truth about it the same way it does for
    any other: `stream_complete: false` and the drops counted so far. Nothing
    about parking changes `current_op_id`, which is what `_end_turn_locked`
    reads — this pins that, so a future card-parking change that ended the
    turn early would be caught here rather than by a client trusting a
    half-received answer.
    """

    def test_shutdown_reports_the_live_drop_count_for_a_card_parked_turn(self):
        h = _Harness()
        h.coord.handle(j.Command("send", "t1", {"input": "x", "interactive": True}))
        h.coord.turn_headers("t1")
        h.coord.turn_record_dropped("t1")
        h.coord.turn_record_dropped("t1")
        # the card answer is queued but never run: the turn is parked on it
        h.coord.handle(j.Command("approve", "a1", {"request_id": "r", "decision": "allow"}))
        assert "a1" in h.coord.outstanding and h.coord.current_op_id == "t1"
        h.coord.shutdown("exit", 0)
        te = next(r for r in h.records() if r["type"] == "TURN_END" and r["op_id"] == "t1")
        assert te["outcome"] == "cancelled_locally"
        assert te["stream_complete"] is False and te["dropped_records"] == 2
        # and the parked answer op still gets its own terminal record
        closing = next(r for r in h.records() if r["type"] == "CLI_ERROR" and r["op_id"] == "a1")
        assert closing["reason"] == "closing" and closing["side_effects"] == "possible"


class TestAnswerLaneCancellation:
    """The answer lane speaks the same deadline vocabulary as every other
    lane: an expired card op has its own HTTP client closed so the request
    unwinds, and is refused up front once too many earlier ones are still
    unwinding.
    """

    def test_approve_deadline_closes_the_calls_own_client(self, monkeypatch):
        closed, released = threading.Event(), threading.Event()

        class FakeClient:
            def close(self):
                closed.set()
                released.set()

        def fake_post(path, **kw):
            kw["on_client"](FakeClient())
            assert released.wait(5), "the deadline never closed the client"
            raise AgnesTransportError("closed")

        monkeypatch.setattr(j, "api_post", fake_post)
        monkeypatch.setattr(j, "CANCEL_DEADLINE_S", 0.05)
        h = _Harness()
        h.coord.handle(j.Command("approve", "a1", {"request_id": "r", "decision": "allow"}))
        h.run_answer()
        assert closed.is_set()
        assert h.records()[-1]["reason"] == "deadline"

    def test_artifacts_deadline_closes_the_calls_own_client(self, monkeypatch):
        closed, released = threading.Event(), threading.Event()

        class FakeClient:
            def close(self):
                closed.set()
                released.set()

        def fake_get(path, **kw):
            kw["on_client"](FakeClient())
            assert released.wait(5), "the deadline never closed the client"
            raise AgnesTransportError("closed")

        monkeypatch.setattr(j, "api_get", fake_get)
        monkeypatch.setattr(j, "HISTORY_DEADLINE_S", 0.05)
        h = _Harness()
        h.coord.handle(j.Command("artifacts", "f1", {}))
        h.run_answer()
        assert closed.is_set()
        assert h.records()[-1]["reason"] == "deadline"

    def test_refused_call_is_a_typed_error_on_this_lane_too(self, monkeypatch):
        monkeypatch.setattr(j, "_ABANDONED_CALLS", j._AbandonedCalls(0))  # always at capacity
        monkeypatch.setattr(j, "api_get", lambda *a, **kw: pytest.fail("nothing may be dispatched"))
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: pytest.fail("nothing may be dispatched"))
        h = _Harness()
        h.coord.handle(j.Command("approve", "a1", {"request_id": "r", "decision": "allow"}))
        h.run_answer()
        r = h.records()[-1]
        assert r["code"] == "transport_error" and r["reason"] == "abandoned_backlog"
        h.coord.handle(j.Command("artifacts", "f1", {}))
        h.run_answer()
        assert h.records()[-1]["reason"] == "abandoned_backlog"


class TestAnswerLaneDeadlines:
    """The answer lane publishes deadlines too, so it gets the same
    `_call_with_deadline` wall clock `cancel`/`history`/`delete`/`upload`
    got — and it needs it most: the lane is single-flight, so a trickling
    `approve`/`answer`/`artifacts` response holds the ONLY answer thread
    past its published deadline and every card queued behind it is refused
    `busy` while the user watches an answered card do nothing.
    """

    @staticmethod
    def _crawling(started, release, result):
        def call(*_a, **_kw):
            started.set()
            assert release.wait(5), "the abandoned request was never released"
            return result

        return call

    def test_approve_deadline_frees_the_single_answer_thread(self, monkeypatch):
        started, release = threading.Event(), threading.Event()
        monkeypatch.setattr(j, "api_post", self._crawling(started, release, _FakeResp(202, {})))
        monkeypatch.setattr(j, "CANCEL_DEADLINE_S", 0.05)
        h = _Harness()
        h.coord.handle(j.Command("approve", "a1", {"request_id": "appr-1", "decision": "allow"}))
        try:
            h.run_answer()  # returns because the deadline ended it, not the response
            assert started.is_set()
            r = h.records()[-1]
            assert r["type"] == "CLI_ERROR" and r["op"] == "approve" and r["op_id"] == "a1"
            assert r["code"] == "transport_error" and r["reason"] == "deadline"
            assert r["side_effects"] == "possible"
            assert "a1" not in h.coord.outstanding
        finally:
            release.set()

    def test_answer_deadline_is_read_from_the_module_at_dispatch(self, monkeypatch):
        """The per-operation httpx timeout stays as a safeguard, but the
        record that resolves the op comes from the wall clock."""
        seen = {}

        def fake_post(path, **kw):
            seen["timeout"] = kw["timeout"]
            return _FakeResp(202, {"delivered": True, "outcome": "accepted_local"})

        monkeypatch.setattr(j, "api_post", fake_post)
        monkeypatch.setattr(j, "CANCEL_DEADLINE_S", 9.0)
        h = _Harness()
        h.coord.handle(j.Command("answer", "q1", {"request_id": "ques-1", "answers": {"Q": "A"}, "dismissed": False}))
        h.run_answer()
        assert seen["timeout"] == 9.0
        assert h.records()[-1]["type"] == "OP_RESULT"

    def test_artifacts_deadline_frees_the_single_answer_thread(self, monkeypatch):
        started, release = threading.Event(), threading.Event()
        monkeypatch.setattr(j, "api_get", self._crawling(started, release, _FakeResp(200, {})))
        monkeypatch.setattr(j, "HISTORY_DEADLINE_S", 0.05)
        h = _Harness()
        h.coord.handle(j.Command("artifacts", "f1", {}))
        try:
            h.run_answer()
            assert started.is_set()
            r = h.records()[-1]
            assert r["type"] == "CLI_ERROR" and r["op"] == "artifacts" and r["op_id"] == "f1"
            assert r["code"] == "transport_error" and r["reason"] == "deadline"
            assert r["side_effects"] == "possible"
            assert "f1" not in h.coord.outstanding
        finally:
            release.set()


class TestTransportFailureReason:
    """Devin round 3: `history`/`upload` labelled every `AgnesTransportError`
    `reason="deadline"`, so a client could not tell an immediate network
    failure from an operation abandoned after its full budget. Only the
    deadline path may say `deadline`.
    """

    def _boom(self, *_a, **_kw):
        raise AgnesTransportError("connection refused")

    def test_history_transport_failure_is_not_labelled_deadline(self, monkeypatch):
        monkeypatch.setattr(j, "api_get", self._boom)
        h = _Harness()
        h.coord.handle(j.Command("history", "h1", {}))
        h.run_pool()
        r = h.records()[-1]
        assert r["code"] == "transport_error" and r["message"] == "connection refused"
        assert "reason" not in r and r["side_effects"] == "possible"

    def test_upload_transport_failure_is_not_labelled_deadline(self, monkeypatch, tmp_path):
        f = tmp_path / "d.csv"
        f.write_text("x\n")
        monkeypatch.setattr(j, "api_post", self._boom)
        h = _Harness()
        h.coord.handle(j.Command("upload", "u1", {"path": str(f), "kind": "data", "as_table": None}))
        h.run_pool()
        r = h.records()[-1]
        assert r["code"] == "transport_error" and "reason" not in r

    def test_deadline_path_still_says_deadline(self, monkeypatch):
        started, release = threading.Event(), threading.Event()
        monkeypatch.setattr(j, "api_get", TestOperationDeadlines._crawling(started, release))
        monkeypatch.setattr(j, "HISTORY_DEADLINE_S", 0.05)
        h = _Harness()
        h.coord.handle(j.Command("history", "h1", {}))
        try:
            h.run_pool()
            assert h.records()[-1]["reason"] == "deadline"
        finally:
            release.set()


class TestUploadDeadline:
    """Devin review: `UPLOAD_DEADLINE_S` was handed to httpx as a scalar
    per-operation timeout (an inactivity budget every byte of progress
    resets), not the wall-clock deadline from dispatch the protocol
    publishes — so a slow-but-progressing upload could run past it forever
    and hold the single upload lane with it.
    """

    def test_slow_upload_is_abandoned_at_the_deadline_and_frees_the_lane(self, monkeypatch, tmp_path):
        f = tmp_path / "d.csv"
        f.write_text("a,b\n1,2\n")
        started = threading.Event()
        release = threading.Event()

        def crawling_post(path, **kw):
            started.set()
            assert release.wait(5), "the abandoned request was never released"
            return _FakeResp(200, {"ok": True})

        monkeypatch.setattr(j, "api_post", crawling_post)
        monkeypatch.setattr(j, "UPLOAD_DEADLINE_S", 0.05)
        h = _Harness()
        h.coord.handle(j.Command("upload", "u1", {"path": str(f), "kind": "data", "as_table": None}))
        try:
            h.run_pool()  # returns only because the deadline, not the request, ended it
            assert started.is_set()
            r = h.records()[-1]
            assert r["type"] == "CLI_ERROR" and r["op"] == "upload" and r["op_id"] == "u1"
            assert r["code"] == "transport_error" and r["reason"] == "deadline"
            assert r["side_effects"] == "possible"
        finally:
            release.set()

    def test_deadline_is_read_from_the_module_at_dispatch_not_baked_into_httpx(self, monkeypatch, tmp_path):
        """The per-operation httpx timeout stays as a safeguard, but the
        record that resolves the op comes from the wall clock."""
        f = tmp_path / "d.csv"
        f.write_text("x\n")
        seen = {}

        def fake_post(path, **kw):
            seen["timeout"] = kw["timeout"]
            return _FakeResp(200, {"ok": True})

        monkeypatch.setattr(j, "api_post", fake_post)
        monkeypatch.setattr(j, "UPLOAD_DEADLINE_S", 12.0)
        h = _Harness()
        h.coord.handle(j.Command("upload", "u1", {"path": str(f), "kind": "data", "as_table": None}))
        h.run_pool()
        assert seen["timeout"] == 12.0
        assert h.records()[-1]["type"] == "OP_RESULT"


class TestDelete:
    def test_delete_is_exclusive_and_exits(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_delete", lambda path, **kw: _FakeResp(204))
        h.coord.handle(j.Command("delete", "d1", {}))
        assert h.coord.phase == "deleting"
        h.coord.handle(j.Command("send", "t1", {"input": "x"}))
        assert h.records()[-1]["code"] == "session_deleting"
        h.run_control()
        r = h.records()
        assert r[-2] == {"type": "OP_RESULT", "op_id": "d1", "op": "delete", "ok": True, "result": {"confirmed": True}}
        assert r[-1]["type"] == "CLI_EXIT" and r[-1]["reason"] == "deleted" and r[-1]["exit_code"] == 0
        assert h.exits == [0]

    def test_delete_failure_still_exits_with_1(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_delete", lambda path, **kw: _FakeResp(500, {"detail": "boom"}))
        h.coord.handle(j.Command("delete", "d1", {}))
        h.run_control()
        r = h.records()
        assert r[-2]["result"]["confirmed"] is False and r[-2]["result"]["error"]["status"] == 500
        assert r[-1]["reason"] == "deleted" and r[-1]["exit_code"] == 1 and h.exits == [1]

    def test_delete_during_turn_ends_turn_cancelled_locally_first(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_delete", lambda path, **kw: _FakeResp(204))
        h.coord.handle(j.Command("send", "t1", {"input": "x"}))
        h.coord.turn_headers("t1")
        h.coord.handle(j.Command("delete", "d1", {}))
        te = next(r for r in h.records() if r["type"] == "TURN_END")
        assert te["outcome"] == "cancelled_locally" and te["request_state"] == "admitted"


class TestQueuedCancelIsNotReportedAsSent:
    """Devin round 4: `dispatched` meant "handed to the control worker", but
    shutdown published it as `request_sent`. A cancel queued behind another
    control job therefore claimed the server had been told to stop a turn
    that was in fact still running.
    """

    def test_shutdown_before_the_worker_runs_reports_request_sent_false(self, monkeypatch):
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: pytest.fail("the worker never ran"))
        h = _Harness()  # `_Harness.control` queues control jobs instead of running them
        h.coord.handle(j.Command("send", "t1", {"input": "x"}))
        h.coord.turn_headers("t1")  # admitted: the cancel is dispatched, not latched
        h.coord.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))
        assert len(h.control) == 1  # queued behind a busy worker, nothing sent
        assert h.coord.pending_cancel["dispatched"] is True and h.coord.pending_cancel["sent"] is False
        h.coord.shutdown("eof", 0)
        ack = next(r for r in h.records() if r["type"] == "OP_RESULT" and r["op_id"] == "c1")
        assert ack["result"] == {"request_sent": False, "applied": None}

    def test_sent_flips_only_when_the_worker_reaches_the_request(self):
        sent_states = []
        c, out, _ = _coord()
        c.handle(j.Command("send", "t1", {"input": "x"}))
        c.turn_headers("t1")

        def fake_post(path, **kw):
            sent_states.append(c.pending_cancel["sent"])  # already true: the POST is going out
            return _FakeResp(202)

        import cli.commands.chat_jsonl as mod

        original = mod.api_post
        mod.api_post = fake_post
        try:
            c.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))  # inline control runner
        finally:
            mod.api_post = original
        assert sent_states == [True]
        assert _records(out)[-1]["result"] == {"request_sent": True, "applied": None}

    def test_latched_cancel_is_still_not_sent(self):
        h = _Harness()
        h.coord.handle(j.Command("send", "t1", {"input": "x"}))  # turn:starting
        h.coord.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))  # latched
        assert h.coord.pending_cancel["dispatched"] is False and h.coord.pending_cancel["sent"] is False
        h.coord.shutdown("exit", 0)
        ack = next(r for r in h.records() if r["type"] == "OP_RESULT" and r["op_id"] == "c1")
        assert ack["result"] == {"request_sent": False, "applied": None}


class TestShutdown:
    def test_exit_writes_terminal_records_in_order_and_hard_exits(self):
        h = _Harness()
        h.coord.handle(j.Command("send", "t1", {"input": "x"}))  # turn:starting
        h.coord.handle(j.Command("cancel", "c1", {"target_op_id": "t1"}))  # latched
        h.coord.handle(j.Command("history", "h1", {}))  # queued
        h.coord.shutdown("exit", 0)
        types = [(r["type"], r.get("op_id")) for r in h.records()]
        assert types == [("TURN_END", "t1"), ("OP_RESULT", "c1"), ("CLI_ERROR", "h1"), ("CLI_EXIT", None)]
        te = h.records()[0]
        assert te["outcome"] == "cancelled_locally" and te["request_state"] == "unknown"
        assert h.records()[1]["result"] == {"request_sent": False, "applied": None}
        assert h.records()[-1] == {
            "type": "CLI_EXIT",
            "op_id": None,
            "reason": "exit",
            "exit_code": 0,
            "session_id": "s1",
        }
        assert h.exits == [0]

    def test_shutdown_is_idempotent_and_nothing_after_cli_exit(self):
        h = _Harness()
        h.coord.shutdown("eof", 0)
        n = len(h.records())
        h.coord.shutdown("exit", 0)
        h.coord.emit(j.event_record("t9", None, {"type": "RUN_STARTED"}))
        h.coord.handle(j.Command("send", "t2", {"input": "x"}))
        assert len(h.records()) == n

    def test_fatal_precedes_completion_records(self):
        h = _Harness()
        h.coord.handle(j.Command("send", "t1", {"input": "x"}))
        h.coord.fatal_from_worker(SystemExit(2))
        r = h.records()
        assert [x["type"] for x in r] == ["FATAL", "TURN_END", "CLI_EXIT"]
        assert r[0]["code"] == "version_floor" and r[-1]["exit_code"] == 2 and h.exits == [2]

    def test_internal_error_maps_to_internal_exit_1(self, capsys):
        h = _Harness()
        h.coord.fatal_from_worker(RuntimeError("bug"))
        assert h.records()[0]["code"] == "internal" and h.exits == [1]
        assert "RuntimeError: bug" in capsys.readouterr().err

    def test_broken_pipe_skips_cli_exit(self):
        class Boom(io.BytesIO):
            def write(self, b):
                raise BrokenPipeError()

        h = _Harness()
        h.coord.output = j.Output(Boom())
        h.coord.fatal_from_worker(BrokenPipeError())
        assert h.exits == [1]


class TestRunJsonlStartup:
    @pytest.fixture(autouse=True)
    def _restore_signal_handlers(self):
        # `run_jsonl` now installs real SIGINT/SIGTERM handlers immediately
        # after `HELLO` (fix round 2, defect 2), so every test in this class
        # that lets `run_jsonl` run for real registers them on *this*
        # process. Save/restore around each test so a later Ctrl-C (or a
        # CI timeout's SIGTERM) in the same pytest session hits the normal
        # default disposition again, not a leftover handler from here that
        # arms a real `os._exit` timer.
        import signal as signal_mod

        saved = {sig: signal_mod.getsignal(sig) for sig in (signal_mod.SIGINT, signal_mod.SIGTERM)}
        yield
        for sig, handler in saved.items():
            signal_mod.signal(sig, handler)

    def test_protocol_mismatch_refuses_before_network(self, monkeypatch, capsys):
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: pytest.fail("no network"))
        exits = []
        monkeypatch.setattr(j, "_hard_exit", lambda code: exits.append(code))
        monkeypatch.setattr("sys.stdin", _idle_stdin())
        code = j.run_jsonl(slug="bot", session_id=None, expected_protocol=2)
        out = [json.loads(l) for l in capsys.readouterr().out.splitlines()]
        assert [r["type"] for r in out] == ["HELLO", "FATAL", "CLI_EXIT"]
        assert out[1]["code"] == "protocol_unsupported" and out[2]["exit_code"] == 2 and code == 2

    def test_startup_failure_after_create_reports_session_id(self, monkeypatch, capsys):
        monkeypatch.setattr("cli.commands.chat.api_post", lambda *a, **kw: _FakeResp(201, {"session_id": "s-new"}))
        monkeypatch.setattr("cli.commands.chat.api_get", lambda *a, **kw: _FakeResp(500, {"detail": "x"}))
        monkeypatch.setattr(j, "_hard_exit", lambda code: None)
        monkeypatch.setattr("sys.stdin", _idle_stdin())
        j.run_jsonl(slug="bot", session_id=None, expected_protocol=None)
        out = [json.loads(l) for l in capsys.readouterr().out.splitlines()]
        assert out[1]["type"] == "FATAL" and out[1]["code"] == "startup_failed" and out[1]["session_id"] == "s-new"
        assert out[2]["type"] == "CLI_EXIT" and out[2]["exit_code"] == 1

    def test_signal_during_startup_between_open_and_resume_aborts_with_cli_exit(self, monkeypatch, capsys):
        # Fix round 2, defect 2: a signal that arrives during the
        # open/resume-session round trip (before any `Coordinator` exists)
        # must still abort with `CLI_EXIT`, reporting the session `_open_
        # session` had already created. Simulated here by having the
        # monkeypatched `_open_session` itself set the shared `_SignalState`
        # object's `reason` — the same effect a real SIGINT handler firing
        # mid-POST would have — captured by monkeypatching
        # `_install_signal_handlers` rather than letting it register real
        # OS signal handlers in this process.
        captured: dict = {}

        def fake_install(state):
            captured["state"] = state

        monkeypatch.setattr(j, "_install_signal_handlers", fake_install)

        def fake_open_session(slug):
            captured["state"].reason = "sigint"
            return "s-new", None

        monkeypatch.setattr("cli.commands.chat._open_session", fake_open_session)
        monkeypatch.setattr(
            "cli.commands.chat._resume_session", lambda session_id: pytest.fail("resume should not be reached")
        )
        exits = []
        monkeypatch.setattr(j, "_hard_exit", lambda code: exits.append(code))
        monkeypatch.setattr("sys.stdin", _idle_stdin())

        code = j.run_jsonl(slug="bot", session_id=None, expected_protocol=None)

        out = [json.loads(l) for l in capsys.readouterr().out.splitlines()]
        assert [r["type"] for r in out] == ["HELLO", "CLI_EXIT"]
        assert out[-1] == {
            "type": "CLI_EXIT",
            "op_id": None,
            "reason": "sigint",
            "exit_code": 130,
            "session_id": "s-new",
        }
        assert exits == [130] and code == 130


class TestStartupHardStops:
    """Devin review: the shared client's response hooks raise two deliberate
    hard stops (`RedirectHardStop`, `SystemExit(2)` for the version floor).
    Raised during session open/resume — before any `Coordinator` exists —
    they used to escape `run_jsonl` entirely, so a client saw `HELLO` then
    EOF instead of the `FATAL` + `CLI_EXIT` the same response produces
    mid-turn.
    """

    @pytest.fixture(autouse=True)
    def _no_real_signal_handlers(self, monkeypatch):
        monkeypatch.setattr(j, "_install_signal_handlers", lambda state: None)
        monkeypatch.setattr("sys.stdin", _idle_stdin())

    def _run(self, monkeypatch, capsys, exc, *, on_resume=False):
        exits = []
        monkeypatch.setattr(j, "_hard_exit", lambda code: exits.append(code))

        def boom(*_a, **_kw):
            raise exc

        if on_resume:
            monkeypatch.setattr("cli.commands.chat._open_session", lambda slug: ("s-new", None))
            monkeypatch.setattr("cli.commands.chat._resume_session", boom)
        else:
            monkeypatch.setattr("cli.commands.chat._open_session", boom)
        code = j.run_jsonl(slug="bot", session_id=None, expected_protocol=None)
        return code, [json.loads(line) for line in capsys.readouterr().out.splitlines()], exits

    def test_version_floor_during_create_is_framed(self, monkeypatch, capsys):
        code, out, exits = self._run(monkeypatch, capsys, SystemExit(2))
        assert [r["type"] for r in out] == ["HELLO", "FATAL", "CLI_EXIT"]
        assert out[1]["code"] == "version_floor" and out[1]["session_id"] is None
        assert out[2]["reason"] == "fatal" and out[2]["exit_code"] == 2
        assert code == 2 and exits == [2]

    def test_redirect_hard_stop_during_resume_reports_the_created_session(self, monkeypatch, capsys):
        code, out, exits = self._run(monkeypatch, capsys, RedirectHardStop("moved"), on_resume=True)
        assert [r["type"] for r in out] == ["HELLO", "FATAL", "CLI_EXIT"]
        assert out[1]["code"] == "redirect_hard_stop" and out[1]["session_id"] == "s-new"
        assert out[2]["exit_code"] == 2 and out[2]["session_id"] == "s-new"
        assert code == 2 and exits == [2]

    def test_unexpected_startup_exception_is_internal(self, monkeypatch, capsys):
        code, out, exits = self._run(monkeypatch, capsys, RuntimeError("nope"))
        assert out[1]["code"] == "internal" and out[1]["message"].startswith("RuntimeError")
        assert out[2]["exit_code"] == 1 and code == 1 and exits == [1]


class TestSignalDuringSlowStartup:
    """Devin review: a signal during a startup request armed the same 2 s
    force-exit timer used for a blocked writer, so a startup slower than
    that died with `os._exit` and no `CLI_EXIT` at all — the transcript
    looked like an unhandled process death. During startup the timer now
    writes the framed record itself.
    """

    @pytest.fixture(autouse=True)
    def _restore_signal_handlers(self):
        import signal as signal_mod

        saved = {sig: signal_mod.getsignal(sig) for sig in (signal_mod.SIGINT, signal_mod.SIGTERM)}
        yield
        for sig, handler in saved.items():
            signal_mod.signal(sig, handler)

    def test_sigterm_while_the_create_is_still_blocked_still_writes_cli_exit(self, monkeypatch, capsys):
        import os
        import signal as signal_mod

        monkeypatch.setattr(j, "HARD_EXIT_S", 0.05)
        monkeypatch.setattr("sys.stdin", _idle_stdin())
        exited = threading.Event()
        exits = []

        def record_exit(code):
            exits.append(code)
            exited.set()

        monkeypatch.setattr(j, "_hard_exit", record_exit)

        def slow_open(slug):
            os.kill(os.getpid(), signal_mod.SIGTERM)
            # Return only once the deadline already fired: this is the
            # scenario — a startup request outliving `HARD_EXIT_S`.
            assert exited.wait(5), "the startup deadline never fired"
            return "s-new", None

        monkeypatch.setattr("cli.commands.chat._open_session", slow_open)
        monkeypatch.setattr(
            "cli.commands.chat._resume_session", lambda sid: pytest.fail("startup must abort on the signal")
        )
        code = j.run_jsonl(slug="bot", session_id=None, expected_protocol=None)
        out = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert [r["type"] for r in out] == ["HELLO", "CLI_EXIT"]  # exactly one terminal record
        assert out[-1]["reason"] == "sigterm" and out[-1]["exit_code"] == 143
        assert code == 143 and exits[0] == 143


class TestStartupAbort:
    """Devin review: `exit`/EOF sent right after `HELLO` could not abort
    startup, because stdin was only read once both startup requests had
    finished — so a client that gave up during a slow create still got a
    session created, resumed and announced. The reader now starts before
    the session calls and the startup checkpoints peek at its queue.
    """

    @pytest.fixture(autouse=True)
    def _no_real_signal_handlers(self, monkeypatch):
        monkeypatch.setattr(j, "_install_signal_handlers", lambda state: None)

    def test_abort_reason_reads_the_queue_without_consuming_it(self):
        lines: queue.Queue = queue.Queue()
        lines.put(b'{"op":"history","op_id":"h1"}\n')
        assert j._startup_abort_reason(lines) is None
        lines.put(b'{"op":"exit","op_id":"e1"}\n')
        assert j._startup_abort_reason(lines) == "exit"
        assert lines.qsize() == 2  # nothing was consumed

    def test_eof_sentinel_is_an_abort(self):
        lines: queue.Queue = queue.Queue()
        lines.put(None)
        assert j._startup_abort_reason(lines) == "eof"

    @pytest.mark.parametrize(
        "line",
        [
            b'{"op":"exit"}\n',  # Devin round 3: no op_id — a bad_request, not a shutdown
            b'{"op":"exit","op_id":""}\n',
            b'{"op":"exit","op_id":7}\n',
            b'{"op":"exit"\n',  # not JSON at all
        ],
    )
    def test_malformed_exit_is_not_an_abort(self, line):
        lines: queue.Queue = queue.Queue()
        lines.put(line)
        assert j._startup_abort_reason(lines) is None

    def test_oversized_op_id_exit_is_not_an_abort(self):
        """Devin (thread on the round-3 fix): the peek must enforce every
        limit the parser does, including `op_id_bytes` — validity cannot
        depend on whether the line arrived before or after `SESSION`."""
        long_id = "x" * (j.LIMITS["op_id_bytes"] + 1)
        lines: queue.Queue = queue.Queue()
        lines.put(json.dumps({"op": "exit", "op_id": long_id}).encode() + b"\n")
        assert j._startup_abort_reason(lines) is None

    def test_oversized_op_id_exit_reaches_the_main_loop_as_bad_request(self):
        long_id = "x" * (j.LIMITS["op_id_bytes"] + 1)
        h = _Harness()
        lines: queue.Queue = queue.Queue()
        lines.put(json.dumps({"op": "exit", "op_id": long_id}).encode() + b"\n")
        lines.put(None)
        assert j._main_loop(h.coord, lines) == 0
        recs = h.records()
        assert recs[0]["code"] == "bad_request" and recs[0]["reason"] == "op_id_too_long"
        assert recs[-1]["reason"] == "eof"  # EOF ended the loop, not the rejected exit

    @staticmethod
    def _exit_line_of_exactly(n_bytes: int, terminator: bytes = b"\n") -> bytes:
        """A valid `exit` command padded (with an ignored field) to exactly
        `n_bytes` of payload, plus the client's line terminator."""
        head = b'{"op":"exit","op_id":"e1","pad":"'
        tail = b'"}'
        line = head + b"p" * (n_bytes - len(head) - len(tail)) + tail
        assert len(line) == n_bytes
        return line + terminator

    @pytest.mark.parametrize("terminator", [b"\n", b"\r\n"])
    def test_exit_at_exactly_the_line_limit_aborts_startup(self, monkeypatch, terminator):
        """Devin rounds 6 and 7: the peek used to parse the terminator too
        (so an exact-limit command was `line_too_long` at startup and a
        valid `exit` in the loop), and the reader used to count a CRLF's
        carriage return against the limit (so the same command was legal
        from an LF client and refused from a CRLF one). One payload
        measurement, one verdict."""
        monkeypatch.setitem(j.LIMITS, "stdin_line_bytes", 128)
        lines: queue.Queue = queue.Queue()
        lines.put(self._exit_line_of_exactly(128, terminator))
        assert j._startup_abort_reason(lines) == "exit"

    @pytest.mark.parametrize("terminator", [b"\n", b"\r\n"])
    def test_the_same_line_is_an_exit_in_the_main_loop(self, monkeypatch, terminator):
        monkeypatch.setitem(j.LIMITS, "stdin_line_bytes", 128)
        h = _Harness()
        lines: queue.Queue = queue.Queue()
        lines.put(self._exit_line_of_exactly(128, terminator))
        assert j._main_loop(h.coord, lines) == 0
        assert h.records()[-1]["reason"] == "exit"  # identical verdict, both places

    @pytest.mark.parametrize("terminator", [b"\n", b"\r\n"])
    def test_one_byte_over_the_limit_is_neither(self, monkeypatch, terminator):
        monkeypatch.setitem(j.LIMITS, "stdin_line_bytes", 128)
        line = self._exit_line_of_exactly(129, terminator)
        lines: queue.Queue = queue.Queue()
        lines.put(line)
        assert j._startup_abort_reason(lines) is None
        h = _Harness()
        lines.put(None)
        assert j._main_loop(h.coord, lines) == 0
        recs = h.records()
        assert recs[0]["code"] == "bad_request" and recs[0]["reason"] == "line_too_long"
        assert recs[-1]["reason"] == "eof"

    @pytest.mark.parametrize("terminator", [b"\n", b"\r\n"])
    def test_the_reader_delivers_the_exact_limit_line_either_way(self, monkeypatch, terminator):
        """End to end through the real reader, not a hand-filled queue: the
        boundary line survives `_read_bounded_line` and still aborts."""
        monkeypatch.setitem(j.LIMITS, "stdin_line_bytes", 128)
        line = self._exit_line_of_exactly(128, terminator)
        lines: queue.Queue = queue.Queue()
        j._stdin_reader_thread(io.BytesIO(line), lines)
        assert j._startup_abort_reason(lines) == "exit"

    def test_the_peek_consumes_no_op_id(self):
        """The peek parses with a throwaway `seen`, so the main loop's own
        uniqueness bookkeeping is untouched by it."""
        h = _Harness()
        line = b'{"op":"exit","op_id":"e1"}\n'
        lines: queue.Queue = queue.Queue()
        lines.put(line)
        assert j._startup_abort_reason(lines) == "exit"
        assert j._startup_abort_reason(lines) == "exit"  # still an exit on a second peek
        lines.put(None)
        assert j._main_loop(h.coord, lines) == 0
        assert h.records()[-1]["reason"] == "exit"  # the real loop still accepted the id

    def test_malformed_exit_reaches_the_main_loop_as_bad_request(self):
        h = _Harness()
        lines: queue.Queue = queue.Queue()
        lines.put(b'{"op":"exit"}\n')
        lines.put(None)
        assert j._main_loop(h.coord, lines) == 0
        recs = h.records()
        assert recs[0]["code"] == "bad_request" and recs[0]["reason"] == "missing_op_id"
        assert recs[-1]["reason"] == "eof"  # the loop kept running; EOF ended it, not the bad line

    def test_send_whose_input_mentions_exit_is_not_an_abort(self):
        lines: queue.Queue = queue.Queue()
        lines.put(b'{"op":"send","op_id":"t1","input":"{\\"op\\":\\"exit\\"}"}\n')
        assert j._startup_abort_reason(lines) is None

    def test_exit_during_a_slow_create_aborts_before_resume(self, monkeypatch, capsys):
        """The scripted stdin sets `delivered` on its *second* `readline`,
        which the reader thread only reaches after the first line is
        already queued — a real happens-before, no sleep."""
        open_started = threading.Event()
        delivered = threading.Event()
        release = threading.Event()

        class ScriptedStdin:
            def __init__(self):
                self._lines = [b'{"op":"exit","op_id":"e1"}\n']

            def readline(self, size=-1):
                if self._lines:
                    # the client gives up only once the create is under way
                    assert open_started.wait(5), "the create never started"
                    return self._lines.pop(0)
                delivered.set()
                release.wait(5)  # hold the reader so no EOF sentinel races the assertion
                return b""

        monkeypatch.setattr("sys.stdin", types.SimpleNamespace(buffer=ScriptedStdin()))

        def slow_open(slug):
            open_started.set()
            assert delivered.wait(5), "the exit line never reached the reader"
            return "s-new", None

        monkeypatch.setattr("cli.commands.chat._open_session", slow_open)
        monkeypatch.setattr(
            "cli.commands.chat._resume_session", lambda sid: pytest.fail("startup must abort before resume")
        )
        exits = []
        monkeypatch.setattr(j, "_hard_exit", lambda code: exits.append(code))
        try:
            code = j.run_jsonl(slug="bot", session_id=None, expected_protocol=None)
        finally:
            release.set()
        out = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
        assert [r["type"] for r in out] == ["HELLO", "CLI_EXIT"]  # no SESSION
        assert out[-1] == {
            "type": "CLI_EXIT",
            "op_id": None,
            "reason": "exit",
            "exit_code": 0,
            "session_id": "s-new",
        }
        assert code == 0 and exits == [0]


class TestShutdownRaceGuards:
    """Fix-round-1 findings 1: nothing gets written after `CLI_EXIT`, ever,
    even when a command's own lock acquisition lands *after* some other
    trigger already ran `shutdown` to completion. Each test calls the
    internal `_op_*`/`_run_*` method directly (bypassing `handle`'s own
    `exited` check) to deterministically reproduce that race without real
    threads.
    """

    def test_delete_in_flight_when_another_shutdown_wins_writes_nothing(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_delete", lambda path, **kw: _FakeResp(204))
        h.coord.handle(j.Command("delete", "d1", {}))  # phase -> deleting; _run_delete queued but not run yet
        assert h.coord.phase == "deleting"
        h.coord.shutdown("eof", 0)  # a different trigger wins the race and finishes shutdown first
        n = len(h.records())
        h.run_control()  # d1's DELETE call now happens, and its post-DELETE write is attempted
        assert len(h.records()) == n  # nothing new: no OP_RESULT d1, no second CLI_EXIT
        assert h.exits == [0]  # hard_exit called exactly once, by the eof shutdown

    def test_pool_op_submitted_after_shutdown_writes_nothing(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(
            j, "api_get", lambda path, **kw: _FakeResp(200, {"state": "active", "agent_id": "a", "messages": []})
        )
        h.coord.shutdown("eof", 0)
        n = len(h.records())
        h.coord._op_history(j.Command("history", "h1", {}))  # simulates handle()'s own race window
        assert h.pool == []  # never enqueued — shutdown would never have a chance to claim it
        assert len(h.records()) == n

    def test_delete_after_shutdown_does_not_reopen_phase_or_run_second_shutdown(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_delete", lambda path, **kw: _FakeResp(204))
        h.coord.shutdown("eof", 0)
        n = len(h.records())
        h.coord._op_delete(j.Command("delete", "d9", {}))  # simulates handle()'s own race window
        assert h.coord.phase == "closing"  # never flipped back to "deleting"
        assert h.control == []  # _run_delete was never dispatched
        assert len(h.records()) == n
        assert h.exits == [0]  # hard_exit still called exactly once


class TestMainLoop:
    """Fix-round-1 finding 2: `_main_loop`, fed by a plain `queue.Queue` so
    it is testable without a real stdin or real signals. Each test also
    proves the specific scenario `_install_signal_handlers` cannot: a
    signal that arrives while the queue is empty still produces the right
    `CLI_EXIT` promptly, because the loop polls with `STDIN_POLL_S` rather
    than blocking forever on an idle queue.
    """

    def test_rejected_line_becomes_bad_request_then_eof_exits(self):
        h = _Harness()
        lines: queue.Queue = queue.Queue()
        lines.put(b'{"op":"nope","op_id":"z"}\n')
        lines.put(None)  # EOF sentinel
        code = j._main_loop(h.coord, lines)
        assert code == 0
        r = h.records()
        assert r[0]["type"] == "CLI_ERROR" and r[0]["code"] == "bad_request" and r[0]["op_id"] == "z"
        assert r[-1]["type"] == "CLI_EXIT" and r[-1]["reason"] == "eof" and r[-1]["exit_code"] == 0

    def test_exit_command_shuts_down_with_exit_0(self):
        h = _Harness()
        lines: queue.Queue = queue.Queue()
        lines.put(b'{"op":"exit","op_id":"e1"}\n')
        code = j._main_loop(h.coord, lines)
        assert code == 0
        assert h.records()[-1] == {
            "type": "CLI_EXIT",
            "op_id": None,
            "reason": "exit",
            "exit_code": 0,
            "session_id": "s1",
        }

    def test_eof_sentinel_alone_shuts_down_with_eof_0(self):
        h = _Harness()
        lines: queue.Queue = queue.Queue()
        lines.put(None)
        code = j._main_loop(h.coord, lines)
        assert code == 0
        assert h.records()[-1]["reason"] == "eof" and h.records()[-1]["exit_code"] == 0

    def test_signal_reason_with_empty_queue_still_shuts_down(self, monkeypatch):
        monkeypatch.setattr(j, "STDIN_POLL_S", 0.01)  # keep the test fast
        h = _Harness()
        lines: queue.Queue = queue.Queue()  # never fed — simulates an idle stdin
        h.coord.signal_reason = "sigint"
        code = j._main_loop(h.coord, lines)
        assert code == 0
        assert h.records()[-1]["reason"] == "sigint" and h.records()[-1]["exit_code"] == 130

    def test_sigterm_reason_maps_to_143(self, monkeypatch):
        monkeypatch.setattr(j, "STDIN_POLL_S", 0.01)
        h = _Harness()
        lines: queue.Queue = queue.Queue()
        h.coord.signal_reason = "sigterm"
        code = j._main_loop(h.coord, lines)
        assert code == 0
        assert h.records()[-1]["reason"] == "sigterm" and h.records()[-1]["exit_code"] == 143


class TestHardExitGuard:
    """Fix-round-1 finding 3: `shutdown`'s real-process check must compare
    against a reference frozen at import time (`_REAL_HARD_EXIT`), never
    against the live `_hard_exit` module global — otherwise the sanctioned
    `monkeypatch.setattr(j, "_hard_exit", recorder)` pattern used throughout
    this file would arm a real 2-second `os._exit` timer inside the test
    process (the recorder becomes indistinguishable from the real thing
    once it *is* the live global).
    """

    def test_monkeypatched_hard_exit_never_arms_the_real_timer(self, monkeypatch):
        armed = []
        monkeypatch.setattr(j, "_arm_hard_deadline", lambda code: armed.append(code))
        exits = []
        monkeypatch.setattr(j, "_hard_exit", lambda code: exits.append(code))
        # Mirrors what `run_jsonl` does: resolve the (now-patched) module
        # global at Coordinator-construction time.
        coord = j.Coordinator(
            output=j.Output(io.BytesIO()),
            session_id="s1",
            turn_runner=lambda c, op_id, text: None,
            control_runner=lambda fn: None,
            hard_exit=j._hard_exit,
        )
        coord.shutdown("exit", 0)
        assert armed == []  # the real hard-deadline timer was never armed
        assert exits == [0]  # the injected recorder still ran


class TestUploadLane:
    """Fix-round-1 finding 4: `upload` no longer shares `history`'s 2-thread
    pool (nor a semaphore) — it has its own dedicated single-thread lane,
    so a slow upload can never leave a queued `history` stuck behind it
    with no deadline and no record.
    """

    def test_history_behind_a_still_queued_upload_still_completes(self, monkeypatch, tmp_path):
        # The harness's default `upload_runner` falls back to `pool_runner`
        # (the same fake list `_Harness` uses for `history`) — this proves
        # the *coordinator's own bookkeeping* never serializes on
        # submission order: `history` can be run to completion while an
        # earlier-submitted `upload` job just sits there, un-run. The real
        # concurrency guarantee (separate threads never blocking each
        # other) is proven directly against `_Pool` below.
        h = _Harness()
        monkeypatch.setattr(
            j, "api_get", lambda path, **kw: _FakeResp(200, {"state": "active", "agent_id": "a", "messages": []})
        )
        h.coord.handle(j.Command("upload", "u1", {"path": str(tmp_path / "big.csv"), "kind": "data", "as_table": None}))
        h.coord.handle(j.Command("history", "h1", {}))
        assert len(h.pool) == 2  # both queued, neither run yet
        h.pool[1]()  # run only the history job — the upload job (index 0) is left "blocked"/un-run
        r = h.records()
        assert r[-1]["type"] == "OP_RESULT" and r[-1]["op"] == "history" and r[-1]["op_id"] == "h1"

    def test_pool_upload_lane_is_independent_of_history_threads(self):
        pool = j._Pool()
        blocking = threading.Event()
        released = threading.Event()

        def slow_upload():
            blocking.wait(timeout=5)

        def quick_history():
            released.set()

        assert pool.submit_upload(slow_upload) is True
        time.sleep(0.05)  # let the dedicated upload thread pick the job up and block
        assert pool.submit(quick_history) is True
        assert released.wait(timeout=2) is True  # history finished without waiting on the blocked upload
        blocking.set()


class TestPoolAndControlWorkerRobustness:
    """Fix-round (final review): a job that raises must never silently kill
    its worker thread — both `_Pool` and `_ControlWorker` wrap every job and
    hand an uncaught exception to `coord.fatal_from_worker` instead.
    """

    def test_pool_job_exception_produces_fatal_internal_and_cli_exit(self):
        out = io.BytesIO()
        pool = j._Pool()
        exits: list[int] = []
        coord = j.Coordinator(
            output=j.Output(out),
            session_id="s1",
            turn_runner=lambda c, op_id, text: None,
            control_runner=lambda fn: None,
            pool_runner=pool.submit,
            hard_exit=lambda code: exits.append(code),
            cli_version="test",
        )
        pool.coord = coord

        def boom():
            raise RuntimeError("bug")

        assert pool.submit(boom) is True
        deadline = time.monotonic() + 2
        while not exits and time.monotonic() < deadline:
            time.sleep(0.01)
        recs = _records(out)
        assert recs[-2]["type"] == "FATAL" and recs[-2]["code"] == "internal"
        assert recs[-1]["type"] == "CLI_EXIT" and recs[-1]["reason"] == "fatal"
        assert exits == [1]

    def test_control_worker_job_exception_calls_fatal_from_worker(self):
        worker = j._ControlWorker()
        calls: list[BaseException] = []

        class FakeCoord:
            def fatal_from_worker(self, exc: BaseException) -> None:
                calls.append(exc)

        worker.coord = FakeCoord()  # type: ignore[assignment]

        def boom():
            raise RuntimeError("bug")

        worker.submit(boom)
        deadline = time.monotonic() + 2
        while not calls and time.monotonic() < deadline:
            time.sleep(0.01)
        assert len(calls) == 1 and isinstance(calls[0], RuntimeError)

    def test_upload_null_byte_path_is_upload_failed_without_network(self, monkeypatch, tmp_path):
        h = _Harness()
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: pytest.fail("no network expected"))
        h.coord.handle(j.Command("upload", "u1", {"path": "a\x00b", "kind": "data", "as_table": None}))
        h.run_pool()
        assert h.records()[-1]["code"] == "upload_failed"

    def test_history_non_json_200_body_is_http_error_not_an_exception(self, monkeypatch):
        h = _Harness()
        monkeypatch.setattr(j, "api_get", lambda path, **kw: _FakeResp(200, body="<html/>"))
        h.coord.handle(j.Command("history", "h1", {}))
        h.run_pool()
        r = h.records()[-1]
        assert r["type"] == "CLI_ERROR" and r["code"] == "http_error" and r["status"] == 200

    def test_upload_non_json_200_body_is_http_error_not_an_exception(self, monkeypatch, tmp_path):
        f = tmp_path / "d.csv"
        f.write_text("a,b\n1,2\n")
        monkeypatch.setattr(j, "api_post", lambda *a, **kw: _FakeResp(200, body="<html/>"))
        h = _Harness()
        h.coord.handle(j.Command("upload", "u1", {"path": str(f), "kind": "data", "as_table": None}))
        h.run_pool()
        r = h.records()[-1]
        assert r["type"] == "CLI_ERROR" and r["code"] == "http_error" and r["status"] == 200


class TestParseCommandRecursionError:
    def test_deeply_nested_array_is_not_json_object_not_an_exception(self):
        raw = ("[" * 20000).encode()
        r = j.parse_command(raw, set())
        assert isinstance(r, j.Rejected)
        assert r.reason == "not_json_object"


class TestStdinLineNormalisation:
    """Devin round 8: `stdin_line` used `rstrip(b"\r\n")`, which eats every
    trailing CR/LF byte. A payload of exactly the limit plus a bare `\r` at
    EOF then measured as the limit and slipped past `line_too_long`. Only
    `\r\n` and `\n` terminate a line here, exactly one of them comes off,
    and everything else is payload.
    """

    @pytest.mark.parametrize(
        "raw,expected",
        [
            (b"x\n", b"x"),
            (b"x\r\n", b"x"),
            (b"x\r", b"x\r"),  # a bare CR is payload, not a terminator
            (b"x\r\r\n", b"x\r"),  # one terminator off; the first CR stays
            (b"x\n\n", b"x\n"),  # never two
            (b"x", b"x"),
            (b"\n", b""),
        ],
    )
    def test_exactly_one_real_terminator_comes_off(self, raw, expected):
        assert j.stdin_line(raw) == expected

    def test_limit_payload_plus_bare_cr_at_eof_is_too_long(self, monkeypatch):
        monkeypatch.setitem(j.LIMITS, "stdin_line_bytes", 32)
        lines: queue.Queue = queue.Queue()
        j._stdin_reader_thread(io.BytesIO(b"a" * 32 + b"\r"), lines)  # no newline: EOF ends it
        items = list(lines.queue)
        assert isinstance(items[0], j._LineTooLong) and items[1] is None

    def test_limit_payload_plus_crlf_is_accepted(self, monkeypatch):
        monkeypatch.setitem(j.LIMITS, "stdin_line_bytes", 32)
        payload = b"a" * 32 + b"\r\n"
        lines: queue.Queue = queue.Queue()
        j._stdin_reader_thread(io.BytesIO(payload), lines)
        assert list(lines.queue) == [payload, None]

    def test_cr_crlf_counts_the_first_cr_as_payload(self, monkeypatch):
        monkeypatch.setitem(j.LIMITS, "stdin_line_bytes", 32)
        lines: queue.Queue = queue.Queue()
        j._stdin_reader_thread(io.BytesIO(b"a" * 32 + b"\r\r\n" + b"ok\n"), lines)
        items = list(lines.queue)
        assert isinstance(items[0], j._LineTooLong)  # payload is 33 bytes, not 32
        assert items[1] == b"ok\n" and items[2] is None
        # one byte less of `a`s and the same line fits
        lines2: queue.Queue = queue.Queue()
        j._stdin_reader_thread(io.BytesIO(b"a" * 31 + b"\r\r\n"), lines2)
        assert list(lines2.queue) == [b"a" * 31 + b"\r\r\n", None]


class TestStdinBounds:
    """Devin review: the 1 MiB `stdin_line_bytes` limit used to apply only
    *after* `readline()` had already allocated the whole line into an
    unbounded queue, so an unterminated multi-GiB write could exhaust
    memory before `parse_command` ever got to reject it.
    """

    def test_over_long_line_is_never_materialized_and_next_line_still_parses(self, monkeypatch):
        monkeypatch.setitem(j.LIMITS, "stdin_line_bytes", 64)

        class CountingStream:
            """Yields an over-long line in slices, then one valid command."""

            def __init__(self):
                self.rest = b"x" * 500 + b"\n" + b'{"op":"exit","op_id":"e1"}\n'
                self.max_returned = 0

            def readline(self, size=-1):
                assert size != -1, "the reader must always cap its read size"
                nl = self.rest.find(b"\n")
                end = size if nl == -1 else min(size, nl + 1)
                chunk, self.rest = self.rest[:end], self.rest[end:]
                self.max_returned = max(self.max_returned, len(chunk))
                return chunk

        stream = CountingStream()
        lines: queue.Queue = queue.Queue()
        j._stdin_reader_thread(stream, lines)
        items = list(lines.queue)
        assert stream.max_returned <= 66  # limit + 2 (room for a CRLF), never the 500-byte line
        assert isinstance(items[0], j._LineTooLong)
        assert items[1] == b'{"op":"exit","op_id":"e1"}\n'
        assert items[2] is None

        h = _Harness()
        code = j._main_loop(h.coord, lines)
        assert code == 0
        recs = h.records()
        assert recs[0]["type"] == "CLI_ERROR" and recs[0]["reason"] == "line_too_long" and recs[0]["op_id"] is None
        assert recs[-1]["type"] == "CLI_EXIT" and recs[-1]["reason"] == "exit"

    @pytest.mark.parametrize("terminator", [b"\n", b"\r\n"])
    def test_exactly_at_the_limit_is_a_normal_line(self, monkeypatch, terminator):
        """`stdin_line_bytes` measures the payload: the terminator, LF or
        CRLF, is never counted against it (Devin round 7 — a CRLF client's
        exact-limit line used to be rejected where an LF client's was not)."""
        monkeypatch.setitem(j.LIMITS, "stdin_line_bytes", 32)
        payload = b"a" * 32 + terminator
        lines: queue.Queue = queue.Queue()
        j._stdin_reader_thread(io.BytesIO(payload), lines)
        assert list(lines.queue) == [payload, None]

    @pytest.mark.parametrize("terminator", [b"\n", b"\r\n"])
    def test_one_byte_of_payload_over_the_limit_is_too_long(self, monkeypatch, terminator):
        monkeypatch.setitem(j.LIMITS, "stdin_line_bytes", 32)
        lines: queue.Queue = queue.Queue()
        j._stdin_reader_thread(io.BytesIO(b"a" * 33 + terminator + b"ok\n"), lines)
        items = list(lines.queue)
        assert isinstance(items[0], j._LineTooLong)
        assert items[1] == b"ok\n" and items[2] is None  # the reader resynchronised on the newline

    def test_reader_blocks_once_the_queue_is_full(self):
        """The hand-off queue is bounded, so an idle consumer backpressures
        the producer instead of letting it buffer stdin without limit.

        Synchronised on the reader actually being parked in `put` — the queue
        reports the attempt — rather than on "it is still alive after 0.5 s",
        and drained with timeouts. The old shape hung for the full pytest
        timeout on a loaded CI shard: it checked `t.is_alive()` and THEN did a
        blocking `get()`, so once the reader had put its last item and was on
        its way out, that `get()` waited forever for an item nobody would
        send (CI run 35405872692, shard 3).
        """

        class _ReportingQueue(queue.Queue):
            """Records every `put` ATTEMPT, so a test can tell "the reader is
            parked trying to hand item N over" from "the reader has not got
            there yet" without guessing at a duration."""

            def __init__(self, maxsize: int) -> None:
                super().__init__(maxsize=maxsize)
                self.attempts = 0
                self.attempted = threading.Condition()

            def put(self, item, block=True, timeout=None):  # type: ignore[override]
                with self.attempted:
                    self.attempts += 1
                    self.attempted.notify_all()
                return super().put(item, block, timeout)

            def wait_for_attempts(self, n: int, timeout: float = 10.0) -> bool:
                with self.attempted:
                    return self.attempted.wait_for(lambda: self.attempts >= n, timeout=timeout)

        lines = _ReportingQueue(maxsize=2)
        stream = io.BytesIO(b'{"op":"history","op_id":"h1"}\n' * 10)
        t = threading.Thread(target=j._stdin_reader_thread, args=(stream, lines), daemon=True)
        t.start()

        # Two items fit; the THIRD put is the one that must block.
        assert lines.wait_for_attempts(3), "the reader never reached its third hand-off"
        assert t.is_alive(), "the reader exited instead of being held by the full queue"
        assert lines.qsize() == 2, "the bounded queue accepted more than its maxsize"

        # Drain until the EOF sentinel, never past it: the reader puts exactly
        # one `None` and then returns, so a `get()` after it would be the hang
        # this test used to have.
        seen = 0
        while True:
            item = lines.get(timeout=10)
            if item is None:
                break
            seen += 1
        assert seen == 10, f"every queued line should have been drained, got {seen}"

        t.join(timeout=10)
        assert not t.is_alive(), "the reader thread outlived its stream"

    def test_run_jsonl_queue_is_bounded(self):
        assert j.STDIN_QUEUE_MAX > 0
        assert "maxsize=STDIN_QUEUE_MAX" in inspect.getsource(j.run_jsonl)


class TestStdinReaderThreadRobustness:
    @pytest.mark.filterwarnings("ignore::pytest.PytestUnhandledThreadExceptionWarning")
    def test_readline_error_still_yields_eof_sentinel_and_main_loop_exits(self):
        # The reader thread's `finally` puts the `None` sentinel and then lets
        # the `OSError` keep propagating — same as production, where this is
        # a daemon thread and nothing needs to catch it. That makes this an
        # *expected* unhandled-thread-exception, hence the filter above.
        class FlakyStream:
            def readline(self, size=-1):
                raise OSError("boom")

        lines: queue.Queue = queue.Queue()
        t = threading.Thread(target=j._stdin_reader_thread, args=(FlakyStream(), lines), daemon=True)
        t.start()
        t.join(timeout=2)
        assert not t.is_alive()

        h = _Harness()
        code = j._main_loop(h.coord, lines)
        assert code == 0
        recs = h.records()
        assert recs[-1]["type"] == "CLI_EXIT" and recs[-1]["reason"] == "eof"
