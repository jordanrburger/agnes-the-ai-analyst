"""``src/artifacts/usage_telemetry.py`` — the OTLP payload shape and
``send_batch``'s SSRF-guarded delivery (spec §2 Records/Pipeline).

Task 5 adds the emit/flush pipeline on top of this module; here only the
two functions this task builds (``build_otlp_payload``, ``send_batch``) are
exercised.
"""

from __future__ import annotations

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
        return 202

    monkeypatch.setattr(ut, "_post_otlp", _fake_post)
    result = ut.send_batch({"resourceLogs": []})
    assert result == {"status_code": 202, "ok": True, "error": None, "duration_ms": pytest.approx(0, abs=50)}
    assert seen["headers"] == {"x-k": "v"}


def test_send_batch_non_2xx_is_not_ok(monkeypatch):
    monkeypatch.setattr(ut, "_resolve_send_target", lambda: ("https://collector.example.com/v1/logs", {}))
    monkeypatch.setattr(ut, "_post_otlp", lambda *a: 503)
    result = ut.send_batch({"resourceLogs": []})
    assert result["ok"] is False
    assert result["status_code"] == 503
    assert "503" in result["error"]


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
