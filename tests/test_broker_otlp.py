"""``POST /api/broker/otlp/v1/{signal}`` — the broker half of the embedded
engine's telemetry egress.

The sandbox's OTLP exporters send their batches to the in-sandbox relay's
``otlp`` scope, which forwards them here with a ``kai_otlp`` ticket and no
other credential. The route must (a) accept exactly that scope, (b) forward
the batch byte-for-byte to the collector the instance's own export points
at, with the operator's headers injected server-side, (c) refuse anything
that is not one of the three OTLP signals, and (d) never echo the
collector's error text back across the isolation boundary.

Uses ``asyncio.run`` like ``tests/test_broker_routes.py``.
"""

from __future__ import annotations

import asyncio
import gzip
import logging

import httpx
import pytest

from src.observability import content_policy as cp
from src.repositories import ticket_repo
from tests.test_otlp_scrub import _attrs, _span, _trace_batch

ENDPOINT = "https://collector.example/otlp/proj/source"


class _FakeCollectorClient:
    status_code = 200
    body = b"\x0a\x00"
    response_headers: dict = {"content-type": "application/x-protobuf"}
    raise_exc: Exception | None = None
    captured: dict = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, *, content=None, headers=None, **k):
        cls = type(self)
        if cls.raise_exc is not None:
            raise cls.raise_exc
        cls.captured = {"url": url, "content": content, "headers": dict(headers or {})}

        class _R:
            status_code = cls.status_code
            headers = dict(cls.response_headers)
            content = cls.body

        return _R()


@pytest.fixture
def otlp_broker(e2e_env, shared_app, monkeypatch):
    import app.api.broker as broker_mod
    from src.observability import otel

    monkeypatch.setattr(otel, "_config_endpoint", lambda: ENDPOINT + "/")  # trailing slash must not double up
    monkeypatch.setattr(otel, "_vault_headers", lambda: "Authorization=Bearer%20s3cr3t, x-team=agnes,")
    _FakeCollectorClient.guarded = []

    def _guarded_client(**kwargs):
        _FakeCollectorClient.guarded.append(kwargs)
        return _FakeCollectorClient()

    monkeypatch.setattr(broker_mod.ssrf_safe_client, "build_async_client", _guarded_client)
    _FakeCollectorClient.status_code = 200
    _FakeCollectorClient.body = b"\x0a\x00"
    _FakeCollectorClient.response_headers = {"content-type": "application/x-protobuf"}
    _FakeCollectorClient.raise_exc = None
    _FakeCollectorClient.captured = {}
    return shared_app


@pytest.fixture
def content_full(monkeypatch):
    """A complete policy record with ``mode: full`` — the only mode in which
    the relay forwards a batch byte-for-byte."""
    # ``workload=None`` default: the relay always calls with ``workload="chat"``
    # (spec 3.6) — accepting the kwarg here is what makes that call agree with
    # a real, unfiltered `content_export_mode`.
    monkeypatch.setattr(cp, "content_export_mode", lambda workload=None: "full")


def _post(app, tok, signal, body=None, headers=None):
    # Default body: a REAL trace batch. Under the default policy (`off`) the
    # relay decodes what it forwards, so a junk placeholder would now be a
    # 400 and every plumbing test would be testing the refusal instead.
    body = _trace_batch() if body is None else body

    async def _run():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.post(
                f"/api/broker/otlp/v1/{signal}",
                headers={"Authorization": f"Bearer {tok}", "content-type": "application/x-protobuf", **(headers or {})},
                content=body,
            )

    return asyncio.run(_run())


def test_forwards_a_batch_with_the_operator_credential_injected(otlp_broker):
    """Metrics carry no content, so they are the signal where the forward is
    still byte-for-byte in every mode — the credential swap is what this
    test is about (traces/logs go through the content policy below)."""
    tok = ticket_repo().mint("chat_otlp", "kai_otlp", ttl_seconds=60)
    r = _post(
        otlp_broker, tok, "metrics", body=b"\x0a\x05hello", headers={"content-encoding": "gzip", "x-api-key": "dummy"}
    )
    assert r.status_code == 200, r.text
    assert r.content == b"\x0a\x00"  # the collector's OTLP success response, as-is
    sent = _FakeCollectorClient.captured
    assert sent["url"] == ENDPOINT + "/v1/metrics"
    assert sent["content"] == b"\x0a\x05hello"
    lowered = {k.lower(): v for k, v in sent["headers"].items()}
    assert lowered["authorization"] == "Bearer s3cr3t"  # percent-decoded, injected server-side
    assert lowered["x-team"] == "agnes"
    assert lowered["content-type"] == "application/x-protobuf"
    assert lowered["content-encoding"] == "gzip"
    assert "x-api-key" not in lowered  # the sandbox's dummy credential never reaches the collector


@pytest.mark.parametrize("signal", ["traces", "metrics", "logs"])
def test_all_three_signals_route_to_their_own_path(otlp_broker, signal, content_full):
    # Under `full` all three forward; the per-mode behaviour is below.
    tok = ticket_repo().mint("chat_otlp_sig", "kai_otlp", ttl_seconds=60)
    assert _post(otlp_broker, tok, signal).status_code == 200
    assert _FakeCollectorClient.captured["url"] == f"{ENDPOINT}/v1/{signal}"


def test_unknown_signal_is_refused_before_the_collector(otlp_broker):
    tok = ticket_repo().mint("chat_otlp_bad", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "profiles")
    assert r.status_code == 404
    assert r.json()["detail"]["code"] == "otlp_signal_not_supported"
    assert _FakeCollectorClient.captured == {}


@pytest.mark.parametrize("scope", ["main", "llm", "kai_mcp"])
def test_other_scopes_are_refused_with_the_scope_mismatch_audit(otlp_broker, scope):
    tok = ticket_repo().mint("chat_otlp_scope", scope, ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces")
    assert r.status_code == 401
    assert r.json()["detail"] == "ticket_scope_mismatch"
    assert _FakeCollectorClient.captured == {}


_EMPTY_RESPONSES = {
    "traces": "opentelemetry.proto.collector.trace.v1.trace_service_pb2.ExportTraceServiceResponse",
    "metrics": "opentelemetry.proto.collector.metrics.v1.metrics_service_pb2.ExportMetricsServiceResponse",
    "logs": "opentelemetry.proto.collector.logs.v1.logs_service_pb2.ExportLogsServiceResponse",
}


def _response_class(signal):
    import importlib

    module, _, name = _EMPTY_RESPONSES[signal].rpartition(".")
    return getattr(importlib.import_module(module), name)


def _unreadable_vault():
    raise RuntimeError("the vault row does not decrypt")


_NO_COLLECTOR = {
    "unset": {"_config_endpoint": lambda: ""},
    "unreadable_endpoint": {"_config_endpoint": lambda: None},
    "refused_endpoint": {"_config_endpoint": lambda: "http://collector.example"},
    "unreadable_vault_row": {"_vault_headers": _unreadable_vault},
    "invalid_vault_row": {"_vault_headers": lambda: "Authorization=secret%0D%0AX-Evil:%201"},
}


@pytest.mark.parametrize("cause", sorted(_NO_COLLECTOR))
@pytest.mark.parametrize("signal", ["traces", "metrics", "logs"])
def test_without_a_collector_a_batch_is_accepted_and_dropped(otlp_broker, monkeypatch, caplog, cause, signal):
    from src.observability import otel

    for name, replacement in _NO_COLLECTOR[cause].items():
        monkeypatch.setattr(otel, name, replacement)
    tok = ticket_repo().mint(f"chat_otlp_off_{cause}_{signal}", "kai_otlp", ttl_seconds=60)
    _post(otlp_broker, tok, signal)
    caplog.clear()

    r = _post(otlp_broker, tok, signal)

    assert r.status_code == 200, r.text
    assert r.headers["content-type"] == "application/x-protobuf"
    response = _response_class(signal).FromString(r.content)
    assert not response.HasField("partial_success")
    assert _FakeCollectorClient.captured == {}
    assert _FakeCollectorClient.guarded == []
    assert [record for record in caplog.records if record.levelno >= logging.INFO and record.name != "httpx"] == []


def test_the_retired_environment_variables_are_no_collector(otlp_broker, monkeypatch):
    from src.observability import otel

    monkeypatch.setattr(otel, "_config_endpoint", lambda: "")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://env-collector.example/base")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "Authorization=Bearer%20from-env")
    tok = ticket_repo().mint("chat_otlp_env", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces")
    assert r.status_code == 200
    assert r.content == b""
    assert _FakeCollectorClient.captured == {}


def test_the_instance_collector_ignores_the_retired_environment_variables(otlp_broker, monkeypatch):
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "https://env-collector.example/base")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_HEADERS", "Authorization=Bearer%20from-env")
    tok = ticket_repo().mint("chat_otlp_both", "kai_otlp", ttl_seconds=60)
    assert _post(otlp_broker, tok, "traces").status_code == 200
    assert _FakeCollectorClient.captured["url"] == ENDPOINT + "/v1/traces"
    assert _FakeCollectorClient.captured["headers"]["Authorization"] == "Bearer s3cr3t"


def test_the_instance_collector_is_reached_only_through_the_egress_guard(otlp_broker):
    tok = ticket_repo().mint("chat_otlp_guard", "kai_otlp", ttl_seconds=60)
    assert _post(otlp_broker, tok, "traces").status_code == 200
    assert len(_FakeCollectorClient.guarded) == 1
    assert _FakeCollectorClient.guarded[0]["https_only"] is True
    assert _FakeCollectorClient.guarded[0]["private_networks"] == "refuse"
    assert _FakeCollectorClient.guarded[0]["follow_redirects"] is False


def test_a_pinned_private_collector_is_reached_with_the_widened_guard(otlp_broker, monkeypatch):
    from src.observability import otel

    monkeypatch.setattr(otel, "_config_endpoint", lambda: "http://collector.internal:4318")
    monkeypatch.setenv("AGNES_CONFIG_ENDPOINT_LOCKS", "observability.otlp.endpoint=http://collector.internal:4318")
    tok = ticket_repo().mint("chat_otlp_pinned", "kai_otlp", ttl_seconds=60)
    assert _post(otlp_broker, tok, "metrics", body=b"\x0a\x05hello").status_code == 200
    assert _FakeCollectorClient.captured["url"] == "http://collector.internal:4318/v1/metrics"
    assert _FakeCollectorClient.guarded[0]["https_only"] is False
    assert _FakeCollectorClient.guarded[0]["private_networks"] == "require"
    assert _FakeCollectorClient.guarded[0]["follow_redirects"] is False


def test_a_collector_the_egress_guard_refuses_is_a_typed_502(otlp_broker):
    from src.net.ssrf_safe_client import SSRFRejected

    _FakeCollectorClient.raise_exc = SSRFRejected("address_in_blocked_range: 10.0.0.1")
    tok = ticket_repo().mint("chat_otlp_refused", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces")
    assert r.status_code == 502
    assert r.json()["detail"]["code"] == "otlp_collector_refused"
    assert "s3cr3t" not in r.text


def test_oversized_batch_is_refused(otlp_broker):
    import app.api.broker as broker_mod

    tok = ticket_repo().mint("chat_otlp_big", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces", body=b"x" * (broker_mod._OTLP_MAX_BODY_BYTES + 1))
    assert r.status_code == 413
    assert _FakeCollectorClient.captured == {}


def test_collector_errors_come_back_as_status_only(otlp_broker):
    _FakeCollectorClient.status_code = 503
    _FakeCollectorClient.body = b'{"error":"tenant quota exceeded for project 12345"}'
    _FakeCollectorClient.response_headers = {"content-type": "application/json", "retry-after": "7"}
    tok = ticket_repo().mint("chat_otlp_err", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces")
    assert r.status_code == 503
    assert r.content == b""  # never the collector's text
    assert r.headers.get("retry-after") == "7"  # the exporter's retry honours it


def test_unreachable_collector_is_a_typed_502(otlp_broker):
    _FakeCollectorClient.raise_exc = httpx.ConnectError("dns")
    tok = ticket_repo().mint("chat_otlp_down", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces")
    assert r.status_code == 502
    assert r.json()["detail"]["code"] == "otlp_collector_unreachable"


def test_declared_oversized_batch_is_refused_before_it_is_read(otlp_broker):
    tok = ticket_repo().mint("chat_otlp_declared", "kai_otlp", ttl_seconds=60)

    async def _run():
        transport = httpx.ASGITransport(app=otlp_broker)
        async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
            return await c.post(
                "/api/broker/otlp/v1/traces",
                headers={"Authorization": f"Bearer {tok}", "content-length": str(64 * 1024 * 1024)},
                content=b"",
            )

    r = asyncio.run(_run())
    assert r.status_code == 413


# ---------------------------------------------------------------------------
# The relay under the content-export policy (spec 3.6) — the sandbox's own
# spans carry prompts, and they obey the same record the app's spans do.
# ---------------------------------------------------------------------------


def test_traces_are_stripped_under_off(otlp_broker):
    tok = ticket_repo().mint("chat_otlp_off_mode", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces", body=_trace_batch())
    assert r.status_code == 200, r.text

    forwarded = _span(_FakeCollectorClient.captured["content"])
    attrs = _attrs(forwarded.attributes)
    assert "gen_ai.prompt" not in attrs
    assert attrs["agnes.content_stripped"].bool_value is True
    # The structural span still reaches the collector.
    assert forwarded.name == "turn" and attrs["agnes.turn_id"].string_value == "t1"
    assert b"jane@example.com" not in _FakeCollectorClient.captured["content"]


def test_traces_are_pseudonymized_under_that_mode(otlp_broker, monkeypatch):
    monkeypatch.setattr(cp, "content_export_mode", lambda workload=None: "pseudonymized")
    monkeypatch.setattr(cp, "_pseudonym_key", lambda: b"k")
    tok = ticket_repo().mint("chat_otlp_pseudo", "kai_otlp", ttl_seconds=60)
    assert _post(otlp_broker, tok, "traces", body=_trace_batch()).status_code == 200

    prompt = _attrs(_span(_FakeCollectorClient.captured["content"]).attributes)["gen_ai.prompt"].string_value
    assert "jane@example.com" not in prompt and "EMAIL_" in prompt


def test_traces_forward_unchanged_under_full(otlp_broker, content_full):
    body = _trace_batch()
    tok = ticket_repo().mint("chat_otlp_full", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces", body=body, headers={"content-encoding": "gzip"})
    assert r.status_code == 200

    sent = _FakeCollectorClient.captured
    assert sent["content"] == body
    assert {k.lower(): v for k, v in sent["headers"].items()}["content-encoding"] == "gzip"


def test_relay_strips_for_chat_when_the_allowlist_excludes_it(otlp_broker, monkeypatch):
    """``mode: full, workloads: [builder]`` (spec 3.6): the relay evaluates
    the policy for workload ``chat`` by definition, so it strips content the
    same way ``off`` would even though the base mode is ``full``."""
    monkeypatch.setattr(cp, "content_export_mode", lambda workload=None: "off" if workload == "chat" else "full")
    tok = ticket_repo().mint("chat_otlp_workload_excluded", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces", body=_trace_batch())
    assert r.status_code == 200, r.text

    forwarded = _span(_FakeCollectorClient.captured["content"])
    attrs = _attrs(forwarded.attributes)
    assert "gen_ai.prompt" not in attrs
    assert attrs["agnes.content_stripped"].bool_value is True
    assert b"jane@example.com" not in _FakeCollectorClient.captured["content"]


def test_logs_are_accepted_and_dropped_under_off(otlp_broker):
    """A log body is free text with no structural half worth keeping, so the
    batch is dropped — with a 2xx, so the sandbox's exporter does not retry
    a decision the operator made."""
    tok = ticket_repo().mint("chat_otlp_logs_off", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "logs", body=b"anything at all")
    assert r.status_code == 200
    assert _FakeCollectorClient.captured == {}


def test_undecodable_traces_batch_is_400(otlp_broker):
    tok = ticket_repo().mint("chat_otlp_junk", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces", body=b"\xff\xfe not a batch")
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "otlp_batch_undecodable"
    assert _FakeCollectorClient.captured == {}  # never forwarded blind


def test_gzip_batch_is_forwarded_uncompressed(otlp_broker):
    tok = ticket_repo().mint("chat_otlp_gzip", "kai_otlp", ttl_seconds=60)
    r = _post(otlp_broker, tok, "traces", body=gzip.compress(_trace_batch()), headers={"content-encoding": "gzip"})
    assert r.status_code == 200

    sent = _FakeCollectorClient.captured
    assert "content-encoding" not in {k.lower() for k in sent["headers"]}
    assert _span(sent["content"]).name == "turn"


def test_metrics_are_never_decoded(otlp_broker):
    """Metrics carry counts, not content: they are forwarded as sent even
    when they are not parseable as anything the relay knows."""
    tok = ticket_repo().mint("chat_otlp_metrics", "kai_otlp", ttl_seconds=60)
    assert _post(otlp_broker, tok, "metrics", body=b"\xff\xfe junk").status_code == 200
    assert _FakeCollectorClient.captured["content"] == b"\xff\xfe junk"


def test_headers_parser_handles_the_baggage_form():
    from app.api.broker import _parse_otlp_headers

    assert _parse_otlp_headers("Authorization=Bearer%20abc,x=1, ,=junk,y = 2 ") == {
        "Authorization": "Bearer abc",
        "x": "1",
        "y": "2",
    }
    assert _parse_otlp_headers("") == {}
