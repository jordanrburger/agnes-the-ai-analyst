"""Every brokered completion becomes one ``llm_calls`` row and one span that
carry the same ids and the same price (spec 3.1) — for agent-less sessions
too, and with ``agnes.user_email`` gone from the span (spec 3.6)."""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from src.repositories import ticket_repo
from tests.test_otel_export import _FakeUpstream, _post, _sse, otel_broker, otel_exporter  # noqa: F401


@pytest.fixture
def ledger(monkeypatch):
    import src.repositories as repos
    from app.api.broker_agent_policy import usage_accumulator

    rows: list[dict] = []

    class _Repo:
        def insert_batch(self, batch):
            rows.extend(dict(r) for r in batch)
            return len(batch)

    # Only the ledger's own two seams: the accumulator's PG gate and the
    # repo the flush reaches for (Postgres-only, and it lands with the
    # migration). Patching `src.repositories.use_pg` itself would flip EVERY
    # factory to Postgres and the test would die resolving `ticket_repo()`.
    monkeypatch.setattr(repos, "llm_calls_repo", lambda: _Repo(), raising=False)
    monkeypatch.setattr("app.api.broker_agent_policy.use_pg", lambda: True)
    usage_accumulator.flush()
    yield rows
    usage_accumulator.flush()
    rows.clear()


def _json_body():
    return json.dumps(
        {
            "id": "msg_1",
            "model": "claude-sonnet-5-20260101",
            "stop_reason": "end_turn",
            "content": [{"type": "text", "text": "answer"}],
            "usage": {
                "input_tokens": 1000,
                "output_tokens": 100,
                "cache_read_input_tokens": 5000,
                "cache_creation_input_tokens": 200,
            },
        }
    ).encode()


def test_buffered_completion_writes_a_priced_row_matching_the_span(otel_broker, otel_exporter, ledger):  # noqa: F811
    from app.api.broker_agent_policy import usage_accumulator
    from src.llm_pricing import call_cost_usd

    _FakeUpstream.body = _json_body()
    tok = ticket_repo().mint("chat_ledger_json", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200, r.text
    usage_accumulator.flush()

    (span,) = otel_exporter.get_finished_spans()
    attrs = dict(span.attributes)
    (row,) = ledger
    expected = round(
        call_cost_usd(
            model="claude-sonnet-5-20260101",
            input_tokens=1000,
            output_tokens=100,
            cache_read_tokens=5000,
            cache_creation_tokens=200,
        ),
        6,
    )
    assert row["cost_usd"] == expected and attrs["agnes.cost_usd"] == expected
    assert row["trace_id"] == format(span.context.trace_id, "032x")
    assert row["span_id"] == format(span.context.span_id, "016x")
    assert row["kind"] == "completion" and row["session_id"] == "chat_ledger_json"
    assert row["workload"] == "chat" and row["purpose"] == "completion"
    assert row["model_requested"] == "claude-sonnet-5" and row["model_response"] == "claude-sonnet-5-20260101"
    assert row["status"] == "ok" and row["http_status"] == 200 and row["stop_reason"] == "end_turn"
    assert row["priced_as"]["price_key"] == "claude-sonnet-5"
    assert row["agent_id"] is None  # agent-less session: recorded all the same
    assert "agnes.user_email" not in attrs
    assert attrs["agnes.workload"] == "chat" and attrs["agnes.purpose"] == "completion"


def test_streamed_completion_writes_a_row_with_stream_completeness(otel_broker, otel_exporter, ledger):  # noqa: F811
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(
        [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {"model": "claude-stream", "usage": {"input_tokens": 20, "output_tokens": 1}},
                },
            ),
            (
                "content_block_start",
                {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            ),
            (
                "content_block_delta",
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}},
            ),
            (
                "message_delta",
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}},
            ),
        ]
    )
    tok = ticket_repo().mint("chat_ledger_sse", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-stream", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200
    usage_accumulator.flush()
    (row,) = ledger
    assert row["stream_complete"] is True and row["stop_reason"] == "end_turn"
    assert row["input_tokens"] == 20 and row["output_tokens"] == 4
    assert row["latency_ms"] is not None and row["latency_ms"] >= 0


def test_interrupted_stream_is_not_an_ok_row(otel_broker, otel_exporter, ledger):  # noqa: F811
    """A stream that stops before its `message_delta` still returns HTTP 200,
    so a status taken from the status code alone would file a half-delivered
    answer under `ok` and flatter every summary built on this ledger. It gets
    its own `incomplete` status instead (review finding)."""
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(
        [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {"model": "claude-stream", "usage": {"input_tokens": 20, "output_tokens": 1}},
                },
            ),
            (
                "content_block_delta",
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hel"}},
            ),
        ]
    )
    tok = ticket_repo().mint("chat_ledger_cut", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-stream", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200
    usage_accumulator.flush()
    (row,) = ledger
    assert row["stream_complete"] is False
    assert row["status"] == "incomplete"
    assert row["error_type"] == "stream_upstream_ended"
    assert row["http_status"] == 200


_STREAM_BODY_REQUEST = {"model": "claude-stream", "stream": True, "messages": [{"role": "user", "content": "hi"}]}


def _partial_stream_events():
    return [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {"model": "claude-stream", "usage": {"input_tokens": 20, "output_tokens": 1}},
            },
        ),
        (
            "content_block_delta",
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hel"}},
        ),
    ]


def _post_then_disconnect(app, tok, path, body: dict) -> None:
    async def _run():
        payload = json.dumps(body).encode()
        first_chunk_sent = asyncio.Event()
        request_delivered = False

        async def receive():
            nonlocal request_delivered
            if not request_delivered:
                request_delivered = True
                return {"type": "http.request", "body": payload, "more_body": False}
            await first_chunk_sent.wait()
            return {"type": "http.disconnect"}

        async def send(message):
            if message["type"] == "http.response.body" and message.get("body"):
                first_chunk_sent.set()

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "query_string": b"",
            "headers": [
                (b"host", b"t"),
                (b"authorization", f"Bearer {tok}".encode()),
                (b"content-type", b"application/json"),
                (b"content-length", str(len(payload)).encode()),
            ],
            "client": ("127.0.0.1", 1),
            "server": ("t", 80),
            "state": {},
        }
        await asyncio.wait_for(app(scope, receive, send), timeout=30)

    asyncio.run(_run())


def test_client_disconnect_mid_stream_is_labelled_as_such(otel_broker, otel_exporter, ledger, caplog):  # noqa: F811
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(_partial_stream_events())
    _FakeUpstream.hang_after_chunks = True
    tok = ticket_repo().mint("chat_ledger_client_gone", "main", ttl_seconds=60)
    with caplog.at_level("WARNING", logger="app.api.broker"):
        _post_then_disconnect(otel_broker, tok, "/api/broker/anthropic/v1/messages", _STREAM_BODY_REQUEST)
    usage_accumulator.flush()
    (row,) = ledger
    assert row["status"] == "incomplete"
    assert row["error_type"] == "stream_client_disconnect"
    assert row["stream_complete"] is False
    cut_logs = [r for r in caplog.records if "streamed completion cut" in r.getMessage()]
    assert len(cut_logs) == 1
    message = cut_logs[0].getMessage()
    assert "stream_client_disconnect" in message and "claude-stream" in message and "bytes_forwarded=" in message


def test_upstream_close_without_a_stop_reason_is_labelled_upstream_ended(
    otel_broker,  # noqa: F811
    otel_exporter,  # noqa: F811
    ledger,  # noqa: F811
    caplog,
):
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(_partial_stream_events())
    tok = ticket_repo().mint("chat_ledger_upstream_closed", "main", ttl_seconds=60)
    with caplog.at_level("WARNING", logger="app.api.broker"):
        r = _post(otel_broker, tok, "/api/broker/anthropic/v1/messages", _STREAM_BODY_REQUEST)
    assert r.status_code == 200
    usage_accumulator.flush()
    (row,) = ledger
    assert row["status"] == "incomplete"
    assert row["error_type"] == "stream_upstream_ended"
    cut_logs = [r for r in caplog.records if "streamed completion cut" in r.getMessage()]
    assert len(cut_logs) == 1
    assert "stream_upstream_ended" in cut_logs[0].getMessage()
    assert "upstream_error_type=None" in cut_logs[0].getMessage()


def _cut_by_in_band_error(otel_broker, ledger, caplog, monkeypatch, *, content_export: bool, ticket: str):  # noqa: F811
    from app.api.broker_agent_policy import usage_accumulator

    monkeypatch.setattr("src.observability.otel.capture_content_enabled", lambda workload=None: content_export)
    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(
        _partial_stream_events()
        + [
            (
                "error",
                {
                    "type": "error",
                    "error": {"type": "overloaded_error", "message": "upstream busy\nINJECTED " + "x" * 400},
                },
            )
        ]
    )
    tok = ticket_repo().mint(ticket, "main", ttl_seconds=60)
    with caplog.at_level("WARNING", logger="app.api.broker"):
        r = _post(otel_broker, tok, "/api/broker/anthropic/v1/messages", _STREAM_BODY_REQUEST)
    assert r.status_code == 200
    usage_accumulator.flush()
    (row,) = ledger
    assert row["status"] == "error"
    assert row["error_type"] == "overloaded_error"
    assert row["http_status"] == 200
    assert "upstream busy" not in json.dumps(row, default=str)
    cut_logs = [r for r in caplog.records if "streamed completion cut" in r.getMessage()]
    assert len(cut_logs) == 1
    assert "overloaded_error" in cut_logs[0].getMessage()
    return cut_logs[0].getMessage()


def test_in_band_error_event_is_an_error_row_typed_by_the_provider(
    otel_broker, otel_exporter, ledger, caplog, monkeypatch  # noqa: F811
):
    logged = _cut_by_in_band_error(
        otel_broker, ledger, caplog, monkeypatch, content_export=False, ticket="chat_ledger_inband_error"
    )
    assert "upstream_error_message=None" in logged
    assert "upstream busy" not in logged
    (span,) = otel_exporter.get_finished_spans()
    assert span.status.status_code.name == "ERROR"
    assert dict(span.attributes)["error.type"] == "overloaded_error"


def test_cut_warning_carries_a_bounded_provider_message_only_under_content_export(
    otel_broker, ledger, caplog, monkeypatch  # noqa: F811
):
    logged = _cut_by_in_band_error(
        otel_broker, ledger, caplog, monkeypatch, content_export=True, ticket="chat_ledger_inband_error_msg"
    )
    assert f"upstream_error_message={('upstream busy INJECTED ' + 'x' * 277)!r}" in logged


def test_a_malformed_block_before_an_in_band_error_still_files_the_error(otel_broker, otel_exporter, ledger):  # noqa: F811
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(
        [
            ("message_start", {"type": "message_start", "message": {"model": "claude-test", "usage": {}}}),
            ("content_block_start", {"type": "content_block_start", "index": "bad", "content_block": {}}),
            ("error", {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}),
        ]
    )
    tok = ticket_repo().mint("chat_ledger_malformed_block", "main", ttl_seconds=60)
    r = _post(otel_broker, tok, "/api/broker/anthropic/v1/messages", _STREAM_BODY_REQUEST)
    assert r.status_code == 200
    usage_accumulator.flush()
    (row,) = ledger
    assert row["status"] == "error"
    assert row["error_type"] == "overloaded_error"


def test_a_model_name_that_is_not_an_identifier_is_not_logged(otel_broker, otel_exporter, ledger, caplog):  # noqa: F811
    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(
        [
            ("message_start", {"type": "message_start", "message": {"model": "evil\nINJECTED line", "usage": {}}}),
            ("error", {"type": "error", "error": {"type": "overloaded_error", "message": "busy"}}),
        ]
    )
    tok = ticket_repo().mint("chat_ledger_model_log", "main", ttl_seconds=60)
    with caplog.at_level("WARNING", logger="app.api.broker"):
        _post(otel_broker, tok, "/api/broker/anthropic/v1/messages", _STREAM_BODY_REQUEST)
    (cut_log,) = [r for r in caplog.records if "streamed completion cut" in r.getMessage()]
    assert "INJECTED" not in cut_log.getMessage()


def test_in_band_error_with_an_unshaped_type_is_recorded_as_unknown(otel_broker, otel_exporter, ledger):  # noqa: F811
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(
        _partial_stream_events()
        + [("error", {"type": "error", "error": {"type": "Quota exceeded for project 123", "message": "x"}})]
    )
    tok = ticket_repo().mint("chat_ledger_inband_unknown", "main", ttl_seconds=60)
    r = _post(otel_broker, tok, "/api/broker/anthropic/v1/messages", _STREAM_BODY_REQUEST)
    assert r.status_code == 200
    usage_accumulator.flush()
    (row,) = ledger
    assert row["status"] == "error"
    assert row["error_type"] == "unknown"


def test_a_stream_that_reaches_its_stop_reason_logs_no_cut(otel_broker, otel_exporter, ledger, caplog):  # noqa: F811
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(
        _partial_stream_events()
        + [
            (
                "message_delta",
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}},
            ),
            ("message_stop", {"type": "message_stop"}),
        ]
    )
    tok = ticket_repo().mint("chat_ledger_stream_ok", "main", ttl_seconds=60)
    with caplog.at_level("WARNING", logger="app.api.broker"):
        r = _post(otel_broker, tok, "/api/broker/anthropic/v1/messages", _STREAM_BODY_REQUEST)
    assert r.status_code == 200
    usage_accumulator.flush()
    (row,) = ledger
    assert row["status"] == "ok" and row["error_type"] is None and row["stream_complete"] is True
    assert not [r for r in caplog.records if "streamed completion cut" in r.getMessage()]


def test_a_complete_stream_and_a_buffered_reply_both_stay_ok(otel_broker, otel_exporter, ledger):  # noqa: F811
    """The counterpart to the test above: `incomplete` must not leak onto a
    stream that finished, nor onto a non-streaming call (which never sets
    `stream_complete` at all)."""
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.content_type = "application/json"
    _FakeUpstream.sse_chunks = None
    tok = ticket_repo().mint("chat_ledger_ok", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-buffered", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200
    usage_accumulator.flush()
    (row,) = ledger
    assert row["status"] == "ok"
    assert row["error_type"] is None
    assert row["stream_complete"] is None


def test_upstream_error_is_an_error_row(otel_broker, otel_exporter, ledger):  # noqa: F811
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.status_code = 529
    _FakeUpstream.body = b'{"error": {"type": "overloaded_error", "message": "busy"}, "request_id": "provider-529"}'
    tok = ticket_repo().mint("chat_ledger_err", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 529
    assert r.content == _FakeUpstream.body
    assert r.headers["x-request-id"] and r.headers["x-request-id"] != "provider-529"
    usage_accumulator.flush()
    (row,) = ledger
    assert row["status"] == "error" and row["http_status"] == 529
    # The provider said WHY in the body it just sent us; repeating the status
    # code into `error_type` threw that away and left every refusal looking
    # alike in the ledger.
    assert row["error_type"] == "overloaded_error"
    assert row["cost_usd"] == 0.0


def test_a_refusal_records_why_as_a_closed_reason_and_never_the_message(otel_broker, otel_exporter, ledger):  # noqa: F811
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.status_code = 400
    _FakeUpstream.body = (
        b'{"error": {"type": "invalid_request_error", "message": "prompt is too long: 215000 tokens > 200000 maximum"}}'
    )
    tok = ticket_repo().mint("chat_ledger_err_reason", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 400
    usage_accumulator.flush()
    (row,) = ledger
    assert row["error_type"] == "invalid_request_error"
    assert row["error_reason"] == "prompt_too_long"
    assert "215000" not in repr(row)


def test_upstream_error_without_a_readable_type_falls_back_to_the_status(
    otel_broker,  # noqa: F811
    otel_exporter,  # noqa: F811
    ledger,  # noqa: F811
):
    """Not every refusal arrives as a Messages-API error envelope — a gateway
    or a proxy in front of the provider can answer with HTML or nothing at
    all. That must still be a row, and still say what little is known."""
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.status_code = 400
    _FakeUpstream.body = b"<html><body>Bad Request</body></html>"
    tok = ticket_repo().mint("chat_ledger_err_opaque", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 400
    usage_accumulator.flush()
    (row,) = ledger
    assert row["status"] == "error" and row["http_status"] == 400
    assert row["error_type"] == "400"
    assert row["cost_usd"] == 0.0


def test_unreachable_upstream_is_an_error_row(otel_broker, otel_exporter, ledger, monkeypatch):  # noqa: F811
    """A completion the provider never answered at all (connect refused, DNS,
    connect timeout) is a call too — recorded as a zero-cost error row, and
    its span is finished rather than abandoned mid-flight."""
    import app.api.broker as broker_mod
    from app.api.broker_agent_policy import usage_accumulator

    class _Unreachable(_FakeUpstream):
        async def send(self, req, stream=False):
            raise httpx.ConnectError("upstream down")

    monkeypatch.setattr(broker_mod.httpx, "AsyncClient", _Unreachable)
    monkeypatch.setattr(broker_mod, "_connect_retry_delay", lambda: 0.0)
    tok = ticket_repo().mint("chat_ledger_unreachable", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 503
    usage_accumulator.flush()
    # A failed connect is re-dialled once, and BOTH attempts are rows: the
    # re-dial must not hide a flaky egress from the ledger. Only the final
    # one carries the completion's span.
    assert len(ledger) == 2, ledger
    for row in ledger:
        assert row["status"] == "error" and row["error_type"] == "ConnectError"
        assert row["http_status"] is None and row["cost_usd"] == 0.0

    (span,) = otel_exporter.get_finished_spans()
    assert span.status.status_code.name == "ERROR"
    traced = [row for row in ledger if row["trace_id"]]
    assert [row["trace_id"] for row in traced] == [format(span.context.trace_id, "032x")]


def test_ledger_rows_are_written_even_when_export_is_off(e2e_env, shared_app, monkeypatch, ledger):
    import app.api.broker as broker_mod
    from app.api.broker_agent_policy import usage_accumulator
    from src.observability import otel

    otel.shutdown_otel()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test")
    monkeypatch.setattr(broker_mod.httpx, "AsyncClient", _FakeUpstream)
    _FakeUpstream.status_code = 200
    _FakeUpstream.content_type = "application/json"
    _FakeUpstream.body = _json_body()
    _FakeUpstream.sse_chunks = []
    tok = ticket_repo().mint("chat_ledger_noexport", "main", ttl_seconds=60)
    r = _post(
        shared_app,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200
    usage_accumulator.flush()
    (row,) = ledger
    assert row["trace_id"] is None and row["span_id"] is None and row["cost_usd"] > 0


def _oversized_stream_events():
    """One ``message_start`` (all four token kinds), enough
    ``content_block_delta`` filler to exceed the broker's 8 MiB full-body
    mirror, and a closing ``message_delta`` with a stop reason and more
    output tokens."""
    events = [
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "model": "claude-stream-big",
                    "usage": {
                        "input_tokens": 500,
                        "output_tokens": 1,
                        "cache_read_input_tokens": 300,
                        "cache_creation_input_tokens": 50,
                    },
                },
            },
        ),
    ]
    chunk_text = "x" * 500_000
    for _ in range(20):  # ~10 MB of content_block_delta payload
        events.append(
            (
                "content_block_delta",
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": chunk_text}},
            )
        )
    events.append(
        (
            "message_delta",
            {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4321}},
        )
    )
    return events


def test_oversized_streamed_completion_recovers_usage_from_edges(otel_broker, otel_exporter, ledger):  # noqa: F811
    """A stream whose body blows past the 8 MiB full mirror still yields a
    priced, complete ``llm_calls`` row and span — from the bounded head/tail
    edges (spec 3.1), not the (now-overflowed) full mirror."""
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(_oversized_stream_events())
    tok = ticket_repo().mint("chat_ledger_oversized", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-stream-big", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200
    usage_accumulator.flush()

    (span,) = otel_exporter.get_finished_spans()
    attrs = dict(span.attributes)
    (row,) = ledger

    assert attrs["gen_ai.usage.input_tokens"] == 500
    assert attrs["gen_ai.usage.output_tokens"] == 4321
    assert attrs["gen_ai.usage.cache_read_input_tokens"] == 300
    assert attrs["gen_ai.usage.cache_creation_input_tokens"] == 50
    assert tuple(attrs["gen_ai.response.finish_reasons"]) == ("end_turn",)
    assert attrs["agnes.response_truncated"] is True
    assert attrs["agnes.cost_usd"] > 0

    assert row["input_tokens"] == 500
    assert row["output_tokens"] == 4321
    assert row["cache_read_tokens"] == 300
    assert row["cache_creation_tokens"] == 50
    assert row["stop_reason"] == "end_turn"
    assert row["stream_complete"] is True
    assert row["response_truncated"] is True
    assert row["cost_usd"] > 0


def test_streamed_completion_under_cap_is_not_flagged_truncated(otel_broker, otel_exporter, ledger):  # noqa: F811
    """An ordinary (non-overflowing) stream is byte-for-byte unchanged by the
    edge buffers: no truncation flag, on the row or the span."""
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(
        [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {"model": "claude-stream", "usage": {"input_tokens": 20, "output_tokens": 1}},
                },
            ),
            (
                "content_block_delta",
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "Hello"}},
            ),
            (
                "message_delta",
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 4}},
            ),
        ]
    )
    tok = ticket_repo().mint("chat_ledger_under_cap", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-stream", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200
    usage_accumulator.flush()

    (span,) = otel_exporter.get_finished_spans()
    attrs = dict(span.attributes)
    (row,) = ledger

    assert row["input_tokens"] == 20 and row["output_tokens"] == 4
    assert row["stop_reason"] == "end_turn" and row["stream_complete"] is True
    assert row["response_truncated"] is False
    assert "agnes.response_truncated" not in attrs


def test_tail_recovers_usage_when_head_misses_message_start(otel_broker, otel_exporter, ledger):  # noqa: F811
    """The pathological case: the head buffer fills before ``message_start``
    ever arrives (a huge non-usage event first). The tail's own
    ``message_delta`` still yields output tokens, model and stop reason —
    only the input/cache tokens (which never left ``message_start``) are
    lost."""
    from app.api.broker_agent_policy import usage_accumulator

    padding_text = "p" * (70 * 1024)  # > the 64 KiB head cap
    events = [
        ("ping", {"type": "ping", "padding": padding_text}),
        (
            "message_start",
            {
                "type": "message_start",
                "message": {"model": "claude-stream-tail", "usage": {"input_tokens": 999, "output_tokens": 1}},
            },
        ),
    ]
    chunk_text = "x" * 500_000
    for _ in range(20):  # push the body past the 8 MiB overflow cap
        events.append(
            (
                "content_block_delta",
                {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": chunk_text}},
            )
        )
    events.append(
        (
            "message_delta",
            {
                "type": "message_delta",
                "model": "claude-stream-tail-final",
                "delta": {"stop_reason": "max_tokens"},
                "usage": {"output_tokens": 777},
            },
        )
    )

    _FakeUpstream.content_type = "text/event-stream"
    _FakeUpstream.sse_chunks = _sse(events)
    tok = ticket_repo().mint("chat_ledger_tail_only", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-stream-tail", "stream": True, "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 200
    usage_accumulator.flush()
    (row,) = ledger

    # message_start's input usage never reached the head buffer — lost, not
    # crashed — but the tail's message_delta still yields output tokens,
    # model and stop reason rather than an empty result.
    assert row["input_tokens"] == 0
    assert row["output_tokens"] == 777
    assert row["model_response"] == "claude-stream-tail-final"
    assert row["stop_reason"] == "max_tokens"
    assert row["response_truncated"] is True


class _ContentNegotiatingUpstream(_FakeUpstream):
    """A provider that honours ``accept-encoding``, the way the real one does.

    An encoding this client cannot decode reaches the broker as opaque bytes
    — httpx leaves a body alone when no decoder in its table matches the
    response's ``content-encoding``. That is exactly what a forwarded ``br``
    did to every non-streaming completion.
    """

    json_body = b"{}"
    # The head of a real Brotli frame, captured off the wire from the
    # provider: whatever it decodes to, it is not JSON.
    opaque_body = b"\x83\xea\x00\x00\x80\xaa\xaa\xaa\xea\xfft\xf5\xe0\xb3:\x80"

    async def send(self, req, stream=False):
        cls = type(self)
        asked = {
            token.strip().lower()
            for key, value in (req["headers"] or {}).items()
            if key.lower() == "accept-encoding"
            for token in value.split(",")
        }
        body = cls.opaque_body if "br" in asked else cls.json_body

        # Not `_FakeUpstream`'s own response: that one eagerly does
        # `body.decode()`, so a compressed body would blow up inside the FAKE
        # and never reach the code under test. A real httpx response hands
        # opaque bytes over without complaint, and so must this one.
        class _R:
            status_code = 200
            headers = {"content-type": "application/json"}
            content = body
            text = body.decode("utf-8", "replace")

            def json(self):
                return json.loads(body)

            async def aread(self):
                return body

            async def aclose(self):
                return None

        return _R()


def test_non_streaming_completion_is_priced_though_the_sandbox_asked_for_brotli(
    otel_broker,  # noqa: F811
    ledger,
    monkeypatch,
):
    """A turn's non-streaming completions must reach the ledger with their
    real tokens, whatever encoding the in-sandbox SDK happened to ask for.

    The SDK sends ``accept-encoding: br, gzip, deflate``. Forwarded verbatim,
    the provider answered in Brotli, httpx (gzip/deflate only) handed
    ``parse_usage`` the compressed bytes, and the row said a billed call cost
    nothing — eight such rows per chat turn, next to the two streamed ones
    that parsed fine because SSE comes back uncompressed.
    """
    import app.api.broker as broker_mod
    from app.api.broker_agent_policy import usage_accumulator

    _ContentNegotiatingUpstream.json_body = _json_body()
    monkeypatch.setattr(broker_mod.httpx, "AsyncClient", _ContentNegotiatingUpstream)
    tok = ticket_repo().mint("chat_ledger_br", "main", ttl_seconds=60)

    async def _run():
        transport = httpx.ASGITransport(app=otel_broker)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.post(
                "/api/broker/anthropic/v1/messages",
                headers={"Authorization": f"Bearer {tok}", "accept-encoding": "br, gzip, deflate"},
                json={"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]},
            )

    r = asyncio.run(_run())
    assert r.status_code == 200
    usage_accumulator.flush()

    (row,) = ledger
    assert (row["input_tokens"], row["output_tokens"]) == (1000, 100)
    assert row["cache_read_tokens"] == 5000 and row["cache_creation_tokens"] == 200
    assert row["cost_usd"] > 0
    assert row["model_response"] == "claude-sonnet-5-20260101" and row["stop_reason"] == "end_turn"
    # ...and the sandbox got a body it can read, not the provider's compressed
    # one under a bare `application/json` (this forward drops the response's
    # `content-encoding`, so an undecoded body would be unreadable there too).
    assert json.loads(r.content)["usage"]["input_tokens"] == 1000


def test_the_negotiating_upstream_really_would_hide_usage_behind_brotli():
    """Guard for the test above: prove the fake is not vacuously cooperative.

    If a forwarded ``br`` did NOT produce an unparseable body, the regression
    test would pass with or without the fix.
    """
    from app.api.broker_agent_policy import parse_usage

    assert parse_usage(_json_body(), "application/json") is not None
    assert parse_usage(_ContentNegotiatingUpstream.opaque_body, "application/json") is None


def test_upstream_error_type_that_is_not_a_class_name_is_refused(otel_broker, otel_exporter, ledger):  # noqa: F811
    """`error.type` is trusted only as far as its SHAPE. An upstream we do not
    control could put anything there — including the request's own text —
    and this row lands whether or not content export is on. Prose in the
    slot is dropped and the status code stands, never a trimmed prefix."""
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.status_code = 400
    _FakeUpstream.body = json.dumps(
        {"error": {"type": "The prompt 'quarterly revenue for ACME' is too long", "message": "..."}}
    ).encode()
    tok = ticket_repo().mint("chat_ledger_err_prose", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 400
    usage_accumulator.flush()
    (row,) = ledger
    assert row["error_type"] == "400"
    (span,) = otel_exporter.get_finished_spans()
    assert dict(span.attributes)["error.type"] == "400"


@pytest.mark.parametrize(
    "name, accepted",
    [
        ("overloaded_error", True),
        ("invalid_request_error", True),
        ("api_error", True),
        ("  rate_limit_error ", True),
        ("Overloaded_Error", False),  # not the API's spelling: refused, not lowercased
        ("model claude-x not found", False),
        ("error-type", False),
        ("", False),
        ("a" * 65, False),
    ],
)
def test_upstream_error_type_shape(name, accepted):
    from app.api.broker import _upstream_error_type

    got = _upstream_error_type(json.dumps({"error": {"type": name, "message": "m"}}).encode())
    assert (got == name.strip()) if accepted else (got is None)


def test_upstream_error_type_is_read_from_the_envelope_only():
    from app.api.broker import _upstream_error_type

    assert _upstream_error_type(None) is None
    assert _upstream_error_type(b"") is None
    assert _upstream_error_type(b"<html>") is None
    assert _upstream_error_type(b'["overloaded_error"]') is None
    assert _upstream_error_type(b'{"error": "overloaded_error"}') is None
    assert _upstream_error_type(b'{"error": {"type": 529}}') is None
    assert _upstream_error_type(b'{"type": "overloaded_error"}') is None


def test_span_and_ledger_label_a_refusal_the_same_way(otel_broker, otel_exporter, ledger):  # noqa: F811
    """A joined observability view (trace ⋈ ledger on the span ids) must not
    read `overloaded_error` on one side and `529` on the other."""
    from app.api.broker_agent_policy import usage_accumulator

    _FakeUpstream.status_code = 529
    _FakeUpstream.body = b'{"error": {"type": "overloaded_error", "message": "busy"}}'
    tok = ticket_repo().mint("chat_ledger_err_span", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 529
    usage_accumulator.flush()
    (row,) = ledger
    (span,) = otel_exporter.get_finished_spans()
    attrs = dict(span.attributes)
    assert row["error_type"] == "overloaded_error"
    assert attrs["error.type"] == "overloaded_error"
    assert attrs["http.response.status_code"] == 529
    assert row["trace_id"] == format(span.context.trace_id, "032x")


def test_a_deeply_nested_refusal_body_still_forwards_and_records(otel_broker, otel_exporter, ledger):  # noqa: F811
    """`json.loads` recurses per nesting level and raises `RecursionError`
    on a few thousand nested arrays. That body is as unreadable as HTML:
    the provider's own status must still reach the client and the ledger,
    never a broker 500 with no row."""
    from app.api.broker import _upstream_error_type
    from app.api.broker_agent_policy import usage_accumulator

    nested = b"[" * 5000 + b"]" * 5000
    assert _upstream_error_type(nested) is None
    assert _upstream_error_type(b'{"error": ' + nested + b"}") is None

    _FakeUpstream.status_code = 400
    _FakeUpstream.body = nested
    tok = ticket_repo().mint("chat_ledger_err_nested", "main", ttl_seconds=60)
    r = _post(
        otel_broker,
        tok,
        "/api/broker/anthropic/v1/messages",
        {"model": "claude-sonnet-5", "messages": [{"role": "user", "content": "hi"}]},
    )
    assert r.status_code == 400
    usage_accumulator.flush()
    (row,) = ledger
    assert row["status"] == "error" and row["http_status"] == 400
    assert row["error_type"] == "400"
