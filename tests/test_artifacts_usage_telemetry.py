"""``src/artifacts/usage_telemetry.py`` — the OTLP payload shape and
``send_batch``'s SSRF-guarded delivery (spec §2 Records/Pipeline).

Task 5 adds the emit/flush pipeline on top of this module; here only the
two functions this task builds (``build_otlp_payload``, ``send_batch``) are
exercised.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from src.artifacts import usage_telemetry as ut

# ---------------------------------------------------------------------------
# build_otlp_payload — golden shape
# ---------------------------------------------------------------------------


def test_build_otlp_payload_golden_shape():
    ts = datetime(2026, 9, 26, 12, 0, 0, tzinfo=UTC)
    records = [
        {
            "timestamp": ts,
            "body": "artifact read",
            "attributes": {
                "event.name": "agnes.artifact.read",
                "agnes.artifact.id": "art_1",
                "agnes.artifact.live_data": True,
                "agnes.artifact.version": 3,
                "agnes.event.id": "evt_1",
                "ignored_none": None,
            },
        }
    ]
    resource = {"service.name": "agnes", "service.version": "1.2.3", "agnes.instance": "demo"}

    payload = ut.build_otlp_payload(records, resource)

    assert payload == {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [
                        {"key": "service.name", "value": {"stringValue": "agnes"}},
                        {"key": "service.version", "value": {"stringValue": "1.2.3"}},
                        {"key": "agnes.instance", "value": {"stringValue": "demo"}},
                    ]
                },
                "scopeLogs": [
                    {
                        "scope": {"name": "agnes.artifacts.usage_telemetry"},
                        "logRecords": [
                            {
                                "timeUnixNano": str(int(ts.timestamp() * 1_000_000_000)),
                                "observedTimeUnixNano": str(int(ts.timestamp() * 1_000_000_000)),
                                "severityText": "INFO",
                                "severityNumber": 9,
                                "body": {"stringValue": "artifact read"},
                                "attributes": [
                                    {"key": "event.name", "value": {"stringValue": "agnes.artifact.read"}},
                                    {"key": "agnes.artifact.id", "value": {"stringValue": "art_1"}},
                                    {"key": "agnes.artifact.live_data", "value": {"boolValue": True}},
                                    {"key": "agnes.artifact.version", "value": {"intValue": "3"}},
                                    {"key": "agnes.event.id", "value": {"stringValue": "evt_1"}},
                                ],
                            }
                        ],
                    }
                ],
            }
        ]
    }


def test_build_otlp_payload_bool_not_encoded_as_int():
    """A bare ``isinstance(value, int)`` check would misencode a bool
    (Python's ``bool`` is an ``int`` subclass) — regression pin."""
    assert ut._any_value(True) == {"boolValue": True}
    assert ut._any_value(False) == {"boolValue": False}
    assert ut._any_value(3) == {"intValue": "3"}


def test_build_otlp_payload_array_value():
    assert ut._any_value(["a", "b"]) == {"arrayValue": {"values": [{"stringValue": "a"}, {"stringValue": "b"}]}}


def test_build_otlp_payload_observed_timestamp_defaults_to_timestamp():
    ts = datetime(2026, 1, 1, tzinfo=UTC)
    payload = ut.build_otlp_payload([{"timestamp": ts, "body": "x", "attributes": {}}], {})
    record = payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
    assert record["timeUnixNano"] == record["observedTimeUnixNano"]


def test_build_otlp_payload_explicit_observed_timestamp():
    ts = datetime(2026, 1, 1, 0, 0, 0, tzinfo=UTC)
    observed = datetime(2026, 1, 1, 0, 5, 0, tzinfo=UTC)
    payload = ut.build_otlp_payload(
        [{"timestamp": ts, "observed_timestamp": observed, "body": "x", "attributes": {}}], {}
    )
    record = payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
    assert record["timeUnixNano"] != record["observedTimeUnixNano"]
    assert record["observedTimeUnixNano"] == str(int(observed.timestamp() * 1_000_000_000))


# ---------------------------------------------------------------------------
# send_batch
# ---------------------------------------------------------------------------


def test_send_batch_no_endpoint_configured(monkeypatch):
    monkeypatch.setattr(ut, "_resolve_send_target", lambda: None)
    result = ut.send_batch({"resourceLogs": []})
    assert result == {
        "status_code": None,
        "ok": False,
        "error": "usage_telemetry endpoint not configured",
        "duration_ms": 0,
    }


def test_send_batch_url_refused(monkeypatch):
    monkeypatch.setattr(ut, "_resolve_send_target", lambda: ("http://collector.example.com/v1/logs", {}))

    def _refuse(url, headers, payload):
        raise ValueError("scheme must be https")

    monkeypatch.setattr(ut, "_post_otlp", _refuse)
    result = ut.send_batch({"resourceLogs": []})
    assert result["ok"] is False
    assert result["status_code"] is None
    assert "scheme must be https" in result["error"]


def test_send_batch_success(monkeypatch):
    monkeypatch.setattr(ut, "_resolve_send_target", lambda: ("https://collector.example.com/v1/logs", {"x-k": "v"}))
    seen = {}

    def _fake_post(url, headers, payload):
        seen["url"] = url
        seen["headers"] = headers
        seen["payload"] = payload
        return 202, b""

    monkeypatch.setattr(ut, "_post_otlp", _fake_post)
    result = ut.send_batch({"resourceLogs": []})
    assert result == {"status_code": 202, "ok": True, "error": None, "duration_ms": pytest.approx(0, abs=50)}
    assert seen["headers"] == {"x-k": "v"}


def test_send_batch_non_2xx_is_not_ok(monkeypatch):
    monkeypatch.setattr(ut, "_resolve_send_target", lambda: ("https://collector.example.com/v1/logs", {}))
    monkeypatch.setattr(ut, "_post_otlp", lambda *a: (503, b""))
    result = ut.send_batch({"resourceLogs": []})
    assert result["ok"] is False
    assert result["status_code"] == 503
    assert "503" in result["error"]


def test_partial_success_parsing_tolerates_empty_and_non_json():
    assert ut.parse_partial_success(b"") == (0, None)
    assert ut.parse_partial_success(b"not json") == (0, None)
    assert ut.parse_partial_success(b"[1, 2]") == (0, None)
    assert ut.parse_partial_success(b"{}") == (0, None)
    assert ut.parse_partial_success(b'{"partialSuccess": {}}') == (0, None)
    # OTLP/JSON encodes int64 as a string; both shapes are accepted.
    body = b'{"partialSuccess": {"rejectedLogRecords": "3", "errorMessage": "bad attr"}}'
    assert ut.parse_partial_success(body) == (3, "bad attr")
    assert ut.parse_partial_success(b'{"partialSuccess": {"rejectedLogRecords": 2}}') == (2, None)
    assert ut.parse_partial_success(b'{"partialSuccess": {"rejectedLogRecords": "x"}}') == (0, None)


def test_send_batch_reports_otlp_partial_success(monkeypatch):
    """A 2xx with ``partialSuccess.rejectedLogRecords`` > 0 is still a
    delivered batch (the OTLP spec forbids retrying rejected records), but
    the rejection is reported: message truncated, control characters and
    any configured header value scrubbed."""
    monkeypatch.setattr(
        ut, "_resolve_send_target", lambda: ("https://collector.example.com/v1/logs", {"Authorization": "sekret-tok"})
    )
    msg = "rejected: token sekret-tok invalid\r\n" + "x" * 1000
    body = json.dumps({"partialSuccess": {"rejectedLogRecords": "4", "errorMessage": msg}}).encode()
    monkeypatch.setattr(ut, "_post_otlp", lambda *a: (200, body))
    result = ut.send_batch({"resourceLogs": []})
    assert result["ok"] is True
    assert result["error"] is None
    assert result["rejected_records"] == 4
    err = result["rejection_error"]
    assert "sekret-tok" not in err
    assert "\r" not in err and "\n" not in err
    assert len(err) <= ut.MAX_REJECTION_MESSAGE_CHARS + 60
    assert err.startswith("the collector rejected 4 record(s)")


def test_send_batch_transport_error_never_raises(monkeypatch):
    monkeypatch.setattr(ut, "_resolve_send_target", lambda: ("https://collector.example.com/v1/logs", {}))

    def _boom(*a):
        raise ConnectionError("connection refused")

    monkeypatch.setattr(ut, "_post_otlp", _boom)
    result = ut.send_batch({"resourceLogs": []})
    assert result["ok"] is False
    assert result["status_code"] is None
    assert "connection refused" in result["error"]


def test_vault_headers_empty_when_unset(monkeypatch):
    class _NoSecret:
        def get(self, key):
            return None

    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: _NoSecret())
    assert ut._vault_headers() == {}


def test_vault_headers_parsed(monkeypatch):
    class _WithSecret:
        def get(self, key):
            assert key == ut.VAULT_HEADERS_KEY
            return "Authorization=Bearer tok,X-Team=data"

    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: _WithSecret())
    assert ut._vault_headers() == {"Authorization": "Bearer tok", "X-Team": "data"}


def test_resolve_send_target_reads_fresh_config(monkeypatch):
    calls = []

    def _fake_config():
        calls.append(1)
        return {"usage_telemetry": {"endpoint": "https://collector.example.com/v1/logs"}}

    monkeypatch.setattr("app.instance_config.artifacts_config", _fake_config)
    monkeypatch.setattr(ut, "_vault_headers", dict)
    assert ut._resolve_send_target() == ("https://collector.example.com/v1/logs", {})
    ut._resolve_send_target()
    assert len(calls) == 2  # read per call, never cached


def test_resolve_send_target_none_when_endpoint_blank(monkeypatch):
    monkeypatch.setattr("app.instance_config.artifacts_config", lambda: {"usage_telemetry": {"endpoint": ""}})
    assert ut._resolve_send_target() is None


# ---------------------------------------------------------------------------
# validate_headers / InvalidHeaders — no secret leak (fix round 1)
# ---------------------------------------------------------------------------


def test_validate_headers_accepts_normal_headers():
    assert ut.validate_headers({"Authorization": "Bearer tok", "X-Team": "data-eng"}) is None


@pytest.mark.parametrize("value", [" Bearer tok", "Bearer tok ", "Bearer\u00a0tok", "Bearer\ttok"])
def test_validate_headers_rejects_values_an_http_client_would_quote(value):
    with pytest.raises(ut.InvalidHeaders):
        ut.validate_headers({"Authorization": value})


def test_validate_headers_rejects_crlf_in_value():
    with pytest.raises(ut.InvalidHeaders) as exc_info:
        ut.validate_headers({"Authorization": "Bearer tok\r\nX-Evil: 1"})
    # the message is ALWAYS the fixed generic text — never the checked value
    assert str(exc_info.value) == "invalid auth header in vault"
    assert "tok" not in str(exc_info.value)
    assert "Evil" not in str(exc_info.value)


def test_validate_headers_rejects_percent_decoded_crlf():
    """The exact reported shape: a vault value carrying a percent-encoded
    CRLF that ``parse_otlp_headers`` faithfully decodes back to real
    control characters."""
    from src.observability.otel import parse_otlp_headers

    headers = parse_otlp_headers("Authorization=secret%0D%0AX-Evil:%201")
    assert "\r\n" in headers["Authorization"]
    with pytest.raises(ut.InvalidHeaders):
        ut.validate_headers(headers)


def test_validate_headers_rejects_nul_byte():
    with pytest.raises(ut.InvalidHeaders):
        ut.validate_headers({"X-Team": "a\x00b"})


def test_validate_headers_rejects_non_token_key():
    with pytest.raises(ut.InvalidHeaders):
        ut.validate_headers({"bad key with spaces": "v"})


def test_validate_headers_rejects_control_char_in_key():
    with pytest.raises(ut.InvalidHeaders):
        ut.validate_headers({"X-Team\r\n": "v"})


def test_vault_headers_raises_invalid_headers_for_a_bad_stored_value(monkeypatch):
    """A row written before this check existed (or written directly against
    the vault) must not reach a send unchecked — re-validated on read."""

    class _BadSecret:
        def get(self, key):
            return "Authorization=tok%0D%0AX-Evil:%201"

    monkeypatch.setattr("src.repositories.system_secrets_repo", lambda: _BadSecret())
    with pytest.raises(ut.InvalidHeaders):
        ut._vault_headers()


def test_send_batch_invalid_headers_returns_fixed_message_not_endpoint_refused(monkeypatch):
    monkeypatch.setattr(
        ut, "_resolve_send_target", lambda: ("https://collector.example.com/v1/logs", {"X-Team": "a\r\nb"})
    )
    result = ut.send_batch({"resourceLogs": []})
    assert result == {
        "status_code": None,
        "ok": False,
        "error": "invalid auth header in vault",
        "duration_ms": pytest.approx(0, abs=50),
    }
    # never "endpoint refused: ..." (that phrasing is for a bad URL, not a bad header)
    assert "endpoint refused" not in result["error"]


def test_post_otlp_maps_httpx_local_protocol_error_to_fixed_message(monkeypatch):
    """Even when ``validate_headers`` misses something the underlying HTTP
    client itself refuses, its own exception text (which would otherwise
    quote the header verbatim) must never reach the caller."""
    import httpx

    def _fake_validate_and_resolve(url):
        return "203.0.113.5"

    class _FakeClient:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def stream(self, *a, **k):
            raise httpx.LocalProtocolError("Illegal header value b'Bearer tok\\r\\nX-Evil: 1'")

    monkeypatch.setattr("app.chat.webhook_delivery.validate_and_resolve", _fake_validate_and_resolve)
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: _FakeClient())
    # bypass the pre-check so the httpx-level mapping is what's exercised
    monkeypatch.setattr(ut, "validate_headers", lambda headers: None)
    with pytest.raises(ut.InvalidHeaders) as exc_info:
        ut._post_otlp("https://collector.example.com/v1/logs", {"Authorization": "ok"}, {"resourceLogs": []})
    assert str(exc_info.value) == "invalid auth header in vault"


# ---------------------------------------------------------------------------
# _nano — exact integer arithmetic (fix round 1: no float)
# ---------------------------------------------------------------------------


def test_nano_matches_known_epoch_offset():
    ts = datetime(1970, 1, 1, 0, 0, 1, tzinfo=UTC)
    assert ut._nano(ts) == str(1_000_000_000)


def test_nano_preserves_microsecond_precision():
    ts = datetime(2026, 9, 26, 12, 0, 0, 123456, tzinfo=UTC)
    expected_seconds = int((ts - datetime(1970, 1, 1, tzinfo=UTC)).total_seconds())
    assert ut._nano(ts) == str(expected_seconds * 1_000_000_000 + 123456 * 1000)


def test_nano_naive_datetime_treated_as_utc():
    aware = datetime(2026, 1, 1, tzinfo=UTC)
    naive = datetime(2026, 1, 1)  # noqa: DTZ001 — the point of the test is that it's naive
    assert ut._nano(aware) == ut._nano(naive)


def test_publish_attributes_describe_the_page_settings_only_while_the_editor_is_on(monkeypatch):
    from src.artifacts.service import ArtifactsService

    monkeypatch.setattr(ArtifactsService, "_web_editor_on", staticmethod(lambda: True))
    plain = ArtifactsService._publish_attributes({"markdown": "# Hi\n"}, "wc:wc_1:3")
    assert plain["agnes.version.source"] == "web_editor"
    assert plain["agnes.page.settings_used"] is False and plain["agnes.page.slides"] is False

    styled = "---\nagnes:\n  font:\n    body: serif\n  mode: slides\n---\n\n# Hi\n"
    attrs = ArtifactsService._publish_attributes({"markdown": styled}, None)
    assert attrs["agnes.version.source"] == "other"
    assert attrs["agnes.page.font.body"] == "serif" and attrs["agnes.page.settings_used"] is True
    assert attrs["agnes.page.slides"] is True

    html = ArtifactsService._publish_attributes({"html": "<p>x</p>"}, None)
    assert not any(key.startswith("agnes.page.") for key in html)

    monkeypatch.setattr(ArtifactsService, "_web_editor_on", staticmethod(lambda: False))
    assert ArtifactsService._publish_attributes({"markdown": "# Hi\n"}, "wc:wc_1:3") == {}
