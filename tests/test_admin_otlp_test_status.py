"""``POST /api/admin/observability/otlp-test`` and ``GET .../otlp-status`` —
the admin UI's connection test and read-only summary of the OTLP trace
export (TEAG-176). The test sends ONE synthetic span to the collector the
instance names, with the vault headers, and reports how it was taken; the
status reports where export goes and the content-export policy without the
recorded basis text."""

from __future__ import annotations

import httpx
import pytest
from cryptography.fernet import Fernet

from app.secrets_vault import _reset_ephemeral_key_for_tests
from src.observability import otel, otel_export

TEST_PATH = "/api/admin/observability/otlp-test"
STATUS_PATH = "/api/admin/observability/otlp-status"
HEADERS_PATH = "/api/admin/observability/otlp-headers"


@pytest.fixture(autouse=True)
def _stable_vault_key(monkeypatch):
    monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
    _reset_ephemeral_key_for_tests()
    yield
    _reset_ephemeral_key_for_tests()


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def sent(monkeypatch):
    """Capture what the endpoint hands the sender; answer ``(200, None)``."""
    calls: list[dict] = []
    answer = {"value": (200, None)}

    def _send(url, headers, resource, timeout_seconds, **guard):
        calls.append({"url": url, "headers": dict(headers), "resource": resource, "guard": guard})
        return answer["value"]

    monkeypatch.setattr(otel_export, "send_test_span", _send)
    return calls, answer


@pytest.mark.parametrize(("method", "path"), [("post", TEST_PATH), ("get", STATUS_PATH)])
def test_admin_only(seeded_app, method, path):
    r = getattr(seeded_app["client"], method)(path, headers=_auth(seeded_app["analyst_token"]))
    assert r.status_code == 403


def test_without_a_collector_nothing_is_sent(seeded_app, sent, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "")
    r = seeded_app["client"].post(TEST_PATH, headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is False and body["status_code"] is None
    assert "observability.otlp.endpoint" in body["error"]
    assert sent[0] == []


_RETIRED_VARIABLES = {
    "OTEL_EXPORTER_OTLP_ENDPOINT": "https://env-collector.example",
    "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": "https://env-collector.example/v1/traces",
    "OTEL_EXPORTER_OTLP_HEADERS": "Authorization=Bearer%20from-env",
}


def test_the_retired_environment_variables_are_not_tested(seeded_app, sent, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "")
    for name, value in _RETIRED_VARIABLES.items():
        monkeypatch.setenv(name, value)
    body = seeded_app["client"].post(TEST_PATH, headers=_auth(seeded_app["admin_token"])).json()
    assert body["ok"] is False
    assert body["error"] == "no collector configured: set observability.otlp.endpoint"
    assert "OTEL_EXPORTER_OTLP_" not in body["error"]
    assert sent[0] == []


def test_a_refused_endpoint_is_reported(seeded_app, sent, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "http://collector.example")
    body = seeded_app["client"].post(TEST_PATH, headers=_auth(seeded_app["admin_token"])).json()
    assert body["ok"] is False
    assert "https" in body["error"]
    assert sent[0] == []


def test_unreadable_headers_stop_the_test(seeded_app, sent, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "https://collector.example")
    monkeypatch.setattr(otel, "configured_headers", lambda: None)
    body = seeded_app["client"].post(TEST_PATH, headers=_auth(seeded_app["admin_token"])).json()
    assert body["ok"] is False
    assert otel.HEADERS_SECRET_NAME in body["error"]
    assert sent[0] == []


def test_a_passing_test_sends_to_the_traces_path_with_the_vault_headers(seeded_app, sent, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "https://collector.example/otlp/")
    admin = _auth(seeded_app["admin_token"])
    client = seeded_app["client"]
    assert client.put(HEADERS_PATH, headers=admin, json={"value": "Authorization=Bearer%20tok"}).status_code == 204

    r = client.post(TEST_PATH, headers=admin)
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True and body["status_code"] == 200 and body["error"] is None
    assert body["endpoint_host"] == "collector.example"
    assert isinstance(body["duration_ms"], int)
    calls, _ = sent
    assert calls[0]["url"] == "https://collector.example/otlp/v1/traces"
    assert calls[0]["headers"] == {"Authorization": "Bearer tok"}
    assert calls[0]["guard"] == {"https_only": True, "private_networks": "refuse"}
    assert "tok" not in r.text


_PINNED = "http://collector.internal:4318"


@pytest.fixture
def pinned_private_collector(monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: _PINNED)
    monkeypatch.setenv("AGNES_CONFIG_ENDPOINT_LOCKS", f"observability.otlp.endpoint={_PINNED}")


def test_a_pinned_private_collector_is_tested_with_the_widened_guard(seeded_app, sent, pinned_private_collector):
    body = seeded_app["client"].post(TEST_PATH, headers=_auth(seeded_app["admin_token"])).json()
    assert body["ok"] is True and body["endpoint_host"] == "collector.internal"
    calls, _ = sent
    assert calls[0]["url"] == f"{_PINNED}/v1/traces"
    assert calls[0]["guard"] == {"https_only": False, "private_networks": "require"}


def test_status_names_a_pinned_private_collector(seeded_app, pinned_private_collector):
    body = seeded_app["client"].get(STATUS_PATH, headers=_auth(seeded_app["admin_token"])).json()
    assert body["source"] == "instance"
    assert body["endpoint_host"] == "collector.internal"
    assert body["endpoint_pinned"] is True
    assert body["endpoint_refused"] is False


def test_a_refusing_collector_is_a_200_with_ok_false(seeded_app, sent, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "https://collector.example")
    sent[1]["value"] = (401, "the collector answered HTTP 401")
    body = seeded_app["client"].post(TEST_PATH, headers=_auth(seeded_app["admin_token"])).json()
    assert body == {**body, "ok": False, "status_code": 401, "error": "the collector answered HTTP 401"}


def test_the_test_is_audited_without_header_values(seeded_app, sent, monkeypatch):
    from src.repositories import audit_repo

    monkeypatch.setattr(otel, "_config_endpoint", lambda: "https://collector.example")
    admin = _auth(seeded_app["admin_token"])
    seeded_app["client"].put(HEADERS_PATH, headers=admin, json={"value": "k=super-secret-value"})
    seeded_app["client"].post(TEST_PATH, headers=admin)
    rows, _ = audit_repo().query(action="observability.otlp_test", limit=5)
    assert rows
    assert "super-secret-value" not in str(rows[0])


def test_the_test_is_rate_limited(seeded_app, sent, monkeypatch):
    from app.auth.rate_limit import limiter

    monkeypatch.setattr(otel, "_config_endpoint", lambda: "")
    admin = _auth(seeded_app["admin_token"])
    limiter.reset()
    limiter.enabled = True
    try:
        codes = [seeded_app["client"].post(TEST_PATH, headers=admin).status_code for _ in range(21)]
    finally:
        limiter.enabled = False
        limiter.reset()
    assert codes[:20] == [200] * 20
    assert codes[20] == 429


# -- the sender itself ------------------------------------------------------


@pytest.fixture
def transport(monkeypatch):
    """Route the SSRF-safe client through a mock transport."""
    box: dict = {}

    def _build_client(**kwargs):
        box["kwargs"] = kwargs
        return httpx.Client(transport=httpx.MockTransport(box["handler"]))

    monkeypatch.setattr("src.net.ssrf_safe_client.build_client", _build_client)
    return box


def _resource():
    return otel._build_resource(None)


def test_the_sender_posts_one_protobuf_span(transport):
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    seen: dict = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        seen["request"] = request
        return httpx.Response(200)

    transport["handler"] = _handler
    status, error = otel_export.send_test_span("https://c.example/v1/traces", {"X-Key": "v"}, _resource(), 5.0)
    assert (status, error) == (200, None)
    assert transport["kwargs"]["https_only"] is True
    assert transport["kwargs"]["follow_redirects"] is False
    req = seen["request"]
    assert req.headers["content-type"] == "application/x-protobuf"
    assert req.headers["x-key"] == "v"
    decoded = ExportTraceServiceRequest.FromString(req.content)
    spans = [s for rs in decoded.resource_spans for ss in rs.scope_spans for s in ss.spans]
    assert [s.name for s in spans] == [otel_export.TEST_SPAN_NAME]


def test_the_sender_hands_the_guard_options_to_the_client(transport):
    transport["handler"] = lambda request: httpx.Response(200)
    assert otel_export.send_test_span(
        "http://collector.internal:4318/v1/traces",
        {},
        _resource(),
        5.0,
        https_only=False,
        private_networks="require",
    ) == (200, None)
    assert transport["kwargs"]["https_only"] is False
    assert transport["kwargs"]["private_networks"] == "require"
    assert transport["kwargs"]["follow_redirects"] is False


def test_the_sender_never_quotes_an_exception_message(transport):
    def _handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("header value super-secret leaked")

    transport["handler"] = _handler
    status, error = otel_export.send_test_span("https://c.example/v1/traces", {}, _resource(), 5.0)
    assert status is None
    assert error == "could not connect (ConnectError)"


def test_the_sender_reports_the_egress_guard_reason(transport):
    from src.net.ssrf_safe_client import SSRFRejected

    def _handler(request: httpx.Request) -> httpx.Response:
        raise SSRFRejected("resolves to a private address")

    transport["handler"] = _handler
    status, error = otel_export.send_test_span("https://c.example/v1/traces", {}, _resource(), 5.0)
    assert status is None
    assert error == "refused by the egress guard: resolves to a private address"


def test_the_sender_reports_a_non_2xx(transport):
    transport["handler"] = lambda request: httpx.Response(403)
    assert otel_export.send_test_span("https://c.example/v1/traces", {}, _resource(), 5.0) == (
        403,
        "the collector answered HTTP 403",
    )


def test_the_sender_fails_when_the_collector_rejects_the_span(transport):
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse

    body = ExportTraceServiceResponse()
    body.partial_success.rejected_spans = 1
    body.partial_success.error_message = "header value super-secret echoed"
    transport["handler"] = lambda request: httpx.Response(200, content=body.SerializeToString())
    status, error = otel_export.send_test_span("https://c.example/v1/traces", {}, _resource(), 5.0)
    assert status == 200
    assert error == "the collector answered HTTP 200 but rejected the test span"


def test_the_sender_accepts_an_unparsable_2xx_body(transport):
    transport["handler"] = lambda request: httpx.Response(200, content=b"not protobuf \xff")
    assert otel_export.send_test_span("https://c.example/v1/traces", {}, _resource(), 5.0) == (200, None)


# -- status -------------------------------------------------------------------


def test_status_when_nothing_is_configured(seeded_app, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "")
    body = seeded_app["client"].get(STATUS_PATH, headers=_auth(seeded_app["admin_token"])).json()
    assert body["source"] is None
    assert body["endpoint_host"] is None
    assert body["endpoint_refused"] is False
    assert body["endpoint_pinned"] is False
    assert body["headers_set"] is False
    assert body["content_export"]["mode"] == "off"
    assert body["content_export"]["basis_recorded"] is False


def test_status_names_the_instance_collector_by_host_only(seeded_app, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "https://collector.example/secret-path/")
    admin = _auth(seeded_app["admin_token"])
    seeded_app["client"].put(HEADERS_PATH, headers=admin, json={"value": "k=v"})
    r = seeded_app["client"].get(STATUS_PATH, headers=admin)
    body = r.json()
    assert body["source"] == "instance"
    assert body["endpoint_host"] == "collector.example"
    assert body["headers_set"] is True and body["headers_valid"] is True
    assert "secret-path" not in r.text


def test_status_ignores_the_retired_environment_variables(seeded_app, monkeypatch):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: "")
    for name, value in _RETIRED_VARIABLES.items():
        monkeypatch.setenv(name, value)
    body = seeded_app["client"].get(STATUS_PATH, headers=_auth(seeded_app["admin_token"])).json()
    assert body["source"] is None
    assert body["endpoint_host"] is None
    assert body["endpoint_refused"] is False
    assert body["headers_set"] is False
    assert body["headers_valid"] is True


@pytest.mark.parametrize("endpoint", ["http://collector.example", None])
def test_status_flags_a_refused_or_unreadable_endpoint(seeded_app, monkeypatch, endpoint):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: endpoint)
    body = seeded_app["client"].get(STATUS_PATH, headers=_auth(seeded_app["admin_token"])).json()
    assert body["source"] is None
    assert body["endpoint_host"] is None
    assert body["endpoint_refused"] is True


@pytest.mark.parametrize("endpoint", ["   ", "/"])
def test_status_treats_a_blank_endpoint_as_unset(seeded_app, monkeypatch, endpoint):
    monkeypatch.setattr(otel, "_config_endpoint", lambda: endpoint)
    body = seeded_app["client"].get(STATUS_PATH, headers=_auth(seeded_app["admin_token"])).json()
    assert body["source"] is None
    assert body["endpoint_refused"] is False


def test_status_shows_the_policy_but_never_the_basis_text(seeded_app, monkeypatch):
    from app.api import admin_otlp_headers
    from src.observability.content_policy import ContentExportPolicy

    policy = ContentExportPolicy(
        mode="pseudonymized",
        placement="operator",
        basis="DPA clause 7.3 confidential",
        approved_by="Jane Doe",
        approved_at="2026-09-01",
        requested_mode="pseudonymized",
        warnings=(),
        workloads=("builder",),
    )
    monkeypatch.setattr(admin_otlp_headers, "load_content_export_policy", lambda: policy)
    r = seeded_app["client"].get(STATUS_PATH, headers=_auth(seeded_app["admin_token"]))
    ce = r.json()["content_export"]
    assert ce == {
        "mode": "pseudonymized",
        "requested_mode": "pseudonymized",
        "placement": "operator",
        "approved_by": "Jane Doe",
        "approved_at": "2026-09-01",
        "basis_recorded": True,
        "workloads": ["builder"],
        "warnings": [],
    }
    assert "DPA clause" not in r.text


def test_status_is_audited_once(seeded_app, monkeypatch):
    from src.repositories import audit_repo

    before = len(audit_repo().query(action="observability.otlp_status.read", limit=100)[0])
    seeded_app["client"].get(STATUS_PATH, headers=_auth(seeded_app["admin_token"]))
    assert len(audit_repo().query(action="observability.otlp_status.read", limit=100)[0]) == before + 1
