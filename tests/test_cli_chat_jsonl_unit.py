from __future__ import annotations

import pytest

import cli.commands.chat_jsonl as j
from cli.client import AgnesTransportError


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
        assert c == j.Command("send", "a", {"input": "hi"})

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
