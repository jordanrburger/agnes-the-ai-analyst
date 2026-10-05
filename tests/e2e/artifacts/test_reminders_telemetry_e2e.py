"""E2E: artifact expiry reminders + workspace usage telemetry against a real
OTLP receiver (spec 2026-09-26, "Testing": "an e2e test against a local OTLP
receiver in the demo stack").

Same opt-in as ``test_artifacts_e2e.py`` (``AGNES_E2E_ARTIFACTS=1``, and
``AGNES_E2E_ARTIFACTS_REUSE=1`` for a stack that is already up), whose
fixtures this module reuses. The stack's ``otlp-sink`` service
(``otlp_sink/sink.py``) records every POST and serves them at
``http://localhost:4318/received``.

The sink is a plain-http container on the compose network, which Agnes'
SSRF guard refuses by design. ``otlp_sink/sitecustomize.py`` — mounted into
the ``app`` container by the compose file, never part of the image — lets
exactly the host ``otlp-sink`` through, so everything below runs the
product code unchanged: the admin config validation, the vault, "Send
test", the reader host, the service hooks and the worker kinds.

The scheduled jobs (flush every minute, daily at 00:15 UTC, reminders every
15 minutes) have no scheduler in this stack, so the test runs each worker
kind once inside the ``app`` container, exactly what the worker would call.

Run::

    AGNES_E2E_ARTIFACTS=1 AGNES_E2E_ARTIFACTS_REUSE=1 \\
        .venv/bin/python -m pytest tests/e2e/artifacts/test_reminders_telemetry_e2e.py -q
"""

from __future__ import annotations

import json
import os
import subprocess
import time
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

# Reused fixtures and helpers from the main suite. Bound by assignment
# (pytest registers any fixture found in a module's globals).
import test_artifacts_e2e as _base

_COMPOSE_FILE = _base._COMPOSE_FILE
_create_artifact = _base._create_artifact
_goto_through_sign_in_gate = _base._goto_through_sign_in_gate
_reader_url = _base._reader_url
artifacts_e2e = _base.artifacts_e2e
api = _base.api
chrome = _base.chrome
page = _base.page

try:
    import httpx
except ImportError:  # pragma: no cover — the fixtures skip first
    httpx = None  # type: ignore[assignment]

_SINK_BASE = f"http://localhost:{os.environ.get('AGNES_E2E_OTLP_SINK_PORT', '4318')}"
#: What the app is configured with — `https`, as every real validation
#: requires; the harness delivers this one host over plain http.
_SINK_LOGS_URL = "https://otlp-sink:4318/v1/logs"
_SINK_HOOK_URL = "https://otlp-sink:4318/hook"
_HEADERS_SECRET = "x-e2e-token=e2e-secret-value"
_DEV_EMAIL = "dev@localhost"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _compose(*args: str, stdin: str | None = None) -> str:
    result = subprocess.run(
        ["docker", "compose", "-f", str(_COMPOSE_FILE), *args],
        input=stdin,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, f"docker compose {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout


def _in_app(code: str) -> Any:
    """Run ``code`` with the app's Python inside the ``app`` container; it
    must print one JSON document as its last line."""
    out = _compose("exec", "-T", "app", "/opt/venv/bin/python", "-", stdin=code)
    return json.loads(out.strip().splitlines()[-1])


def _psql(sql: str) -> str:
    return _compose("exec", "-T", "postgres", "psql", "-U", "agnes", "-d", "agnes", "-tAc", sql).strip()


def _flush_all() -> list[dict]:
    """Drain the outbox the way the every-minute flush would."""
    results = []
    for _ in range(10):
        res = _in_app(
            "import json\nfrom src.artifacts.usage_telemetry import flush\nprint(json.dumps(flush(), default=str))"
        )
        results.append(res)
        if res.get("status") != "ok" or not res.get("sent"):
            break
    return results


def _sink_clear() -> None:
    httpx.delete(f"{_SINK_BASE}/received", timeout=10).raise_for_status()


def _sink_requests(path_prefix: str = "") -> list[dict]:
    reqs = httpx.get(f"{_SINK_BASE}/received", timeout=10).json()["requests"]
    return [r for r in reqs if r["path"].startswith(path_prefix)]


def _any_value(value: dict) -> Any:
    if "stringValue" in value:
        return value["stringValue"]
    if "boolValue" in value:
        return value["boolValue"]
    if "intValue" in value:
        return int(value["intValue"])
    if "doubleValue" in value:
        return value["doubleValue"]
    if "arrayValue" in value:
        return [_any_value(v) for v in value["arrayValue"].get("values", [])]
    return value


def _records() -> list[dict]:
    """Every OTLP log record the sink received, attributes flattened."""
    out = []
    for req in _sink_requests("/v1/logs"):
        for rl in req["body"]["resourceLogs"]:
            resource = {a["key"]: _any_value(a["value"]) for a in rl["resource"]["attributes"]}
            for sl in rl["scopeLogs"]:
                for rec in sl["logRecords"]:
                    attrs = {a["key"]: _any_value(a["value"]) for a in rec.get("attributes", [])}
                    out.append({"resource": resource, "attrs": attrs, "record": rec})
    return out


def _records_for(artifact_id: str) -> list[dict]:
    return [r for r in _records() if r["attrs"].get("agnes.artifact.id") == artifact_id]


def _save_config(api_client, **telemetry) -> None:
    resp = api_client.post("/api/admin/server-config", json={"sections": {"artifacts": {"usage_telemetry": telemetry}}})
    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def sink(artifacts_e2e):
    try:
        httpx.get(f"{_SINK_BASE}/received", timeout=5).raise_for_status()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"otlp-sink not reachable at {_SINK_BASE} ({exc}) — bring the stack up with it")
    return _SINK_BASE


@pytest.fixture(scope="module")
def configured(api, sink):
    """(a) Configure telemetry exactly as an admin would: server-config
    keys, then the vault headers."""
    _save_config(api, enabled=True, endpoint=_SINK_LOGS_URL, scope="all", include_identity=True, events=True)
    resp = api.put("/api/admin/artifacts/usage-telemetry/headers", json={"value": _HEADERS_SECRET})
    assert resp.status_code == 204, resp.text
    # Start from an empty outbox view: anything queued before this module
    # (seeded activity) is sent now and forgotten.
    _flush_all()
    _sink_clear()
    yield
    _save_config(api, enabled=False)


# ---------------------------------------------------------------------------
# (a) Setup, headers, Send test, status
# ---------------------------------------------------------------------------


def test_a_send_test_reaches_the_collector_with_vault_headers(api, configured):
    presence = api.get("/api/admin/artifacts/usage-telemetry/headers")
    assert presence.status_code == 200 and presence.json() == {"has_value": True}
    assert "e2e-secret-value" not in presence.text

    resp = api.post("/api/admin/artifacts/usage-telemetry/test")
    assert resp.status_code == 200, resp.text
    result = resp.json()
    assert result["ok"] is True and result["status_code"] == 200, result

    reqs = _sink_requests("/v1/logs")
    assert len(reqs) == 1
    assert reqs[0]["headers"].get("x-e2e-token") == "e2e-secret-value"
    assert reqs[0]["headers"].get("Content-Type") == "application/json"
    records = _records()
    assert len(records) == 1
    assert records[0]["attrs"]["event.name"] == "agnes.artifacts.usage_telemetry.test"
    assert records[0]["resource"]["service.name"] == "agnes"
    assert "agnes.instance" in records[0]["resource"]
    assert records[0]["record"]["severityText"] == "INFO"
    assert records[0]["record"]["timeUnixNano"].isdigit()

    status = api.get("/api/admin/artifacts/usage-telemetry/status").json()
    assert status["enabled"] is True
    assert status["endpoint_host"] == "otlp-sink"
    assert status["headers_set"] is True
    assert status["last_success_at"]
    assert status["paused"] is False


def test_a_config_refuses_plain_http_endpoint(api, configured):
    resp = api.post(
        "/api/admin/server-config",
        json={"sections": {"artifacts": {"usage_telemetry": {"endpoint": "http://otlp-sink:4318/v1/logs"}}}},
    )
    assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# (b) Live events: read, version, comment, sharing; identity; scope
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def static_artifact(api, configured):
    return _create_artifact(
        api,
        title="E2E telemetry (static)",
        markdown="# Telemetry\n\nA static artifact the usage telemetry e2e opens.",
        visibility="instance",
    )


def test_b_events_reach_the_collector(artifacts_e2e, api, page, static_artifact):
    _, reader_base = artifacts_e2e
    art = static_artifact
    _sink_clear()

    # A read on the reader host, signed in through the instance handoff.
    _goto_through_sign_in_gate(page, _reader_url(reader_base, art["share_id"]))
    assert page.url.endswith(f"/p/{art['share_id']}"), page.url

    resp = api.post(f"/api/artifacts/{art['id']}/versions", json={"markdown": "# Telemetry\n\nVersion two.", "base_version": art.get("head_version") or 1})
    assert resp.status_code in (200, 201), resp.text
    resp = api.post(f"/api/artifacts/{art['id']}/comments", json={"body": "SECRET-COMMENT-TEXT please check"})
    assert resp.status_code in (200, 201), resp.text
    resp = api.put(
        f"/api/sharing/artifact/{art['id']}",
        json={"users": [{"email": "alice@example.com", "level": "reader"}]},
    )
    assert resp.status_code == 200, resp.text

    _flush_all()
    records = _records_for(art["id"])
    by_name: dict[str, list[dict]] = {}
    for r in records:
        by_name.setdefault(r["attrs"]["event.name"], []).append(r["attrs"])
    for name in (
        "agnes.artifact.read",
        "agnes.artifact.version",
        "agnes.artifact.comment",
        "agnes.artifact.sharing",
    ):
        assert name in by_name, f"{name} not received; got {sorted(by_name)}"

    read = by_name["agnes.artifact.read"][0]
    assert read["agnes.read.kind"] == "user"
    assert read["agnes.read.route"] == "page"
    assert read["user.email"] == _DEV_EMAIL
    assert read["agnes.artifact.data_mode"] == "none"
    assert read["agnes.artifact.live_data"] is False
    assert len(by_name["agnes.artifact.read"]) == 1, "the 15-minute read dedupe let a second open through"

    assert {v["agnes.version.action"] for v in by_name["agnes.artifact.version"]} >= {"publish"}
    assert by_name["agnes.artifact.version"][0]["user.email"] == _DEV_EMAIL
    assert by_name["agnes.artifact.comment"][0]["agnes.comment.action"] == "create"
    sharing = by_name["agnes.artifact.sharing"][-1]
    assert sharing["agnes.sharing.people_count"] == 1
    assert "alice@example.com" in sharing["agnes.sharing.added_user_emails"]

    raw = json.dumps([r["body"] for r in _sink_requests("/v1/logs")])
    assert "SECRET-COMMENT-TEXT" not in raw, "comment text leaked into telemetry"
    # The share id equals the artifact id (which IS sent); the link is not.
    assert f"/p/{art['share_id']}" not in raw and "hub.localhost" not in raw, "a share link leaked into telemetry"
    assert "e2e-secret-value" not in raw

    ids = [r["attrs"]["agnes.event.id"] for r in records]
    assert len(ids) == len(set(ids))


def test_b_identity_off_drops_user_attributes(api, static_artifact):
    _save_config(api, include_identity=False)
    try:
        _sink_clear()
        resp = api.post(f"/api/artifacts/{static_artifact['id']}/comments", json={"body": "identity off"})
        assert resp.status_code in (200, 201), resp.text
        _flush_all()
        comments = [
            r["attrs"]
            for r in _records_for(static_artifact["id"])
            if r["attrs"]["event.name"] == "agnes.artifact.comment"
        ]
        assert comments, "no comment event received"
        assert all("user.email" not in c and "user.id" not in c for c in comments)
    finally:
        _save_config(api, include_identity=True)


def test_b_scope_live_skips_static_artifacts(api, static_artifact):
    live = api.get("/api/artifacts", params={"has_live_data": "true", "view": "mine"}).json()["data"]
    _save_config(api, scope="live")
    try:
        _sink_clear()
        resp = api.post(f"/api/artifacts/{static_artifact['id']}/comments", json={"body": "scope live"})
        assert resp.status_code in (200, 201), resp.text
        live_id = None
        for row in live:
            if row.get("status") != "final":
                r = api.post(f"/api/artifacts/{row['id']}/comments", json={"body": "scope live, live artifact"})
                if r.status_code in (200, 201):
                    live_id = row["id"]
                    break
        _flush_all()
        assert _records_for(static_artifact["id"]) == [], "a static artifact's event was sent with scope=live"
        # A seeded stack has live artifacts (demo/seed.py); a bare one may not.
        if live_id is not None:
            live_records = _records_for(live_id)
            assert live_records, "a live artifact's event was not sent with scope=live"
            assert live_records[0]["attrs"]["agnes.artifact.live_data"] is True
    finally:
        _save_config(api, scope="all")


# ---------------------------------------------------------------------------
# (c) Daily summary
# ---------------------------------------------------------------------------


def test_c_daily_summary_for_yesterday(api, static_artifact):
    art_id = static_artifact["id"]
    # Move this artifact's activity to yesterday (UTC): its recorded read and
    # one comment thread. Already sent, so the flush never sees them again.
    _psql(
        "UPDATE artifact_usage_events SET occurred_at = occurred_at - interval '1 day' "
        f"WHERE artifact_id = '{art_id}' AND event_name = 'agnes.artifact.read'"
    )
    _psql(
        "UPDATE artifact_comment_threads SET created_at = created_at - interval '1 day' "
        f"WHERE id = (SELECT id FROM artifact_comment_threads WHERE artifact_id = '{art_id}' "
        "ORDER BY created_at LIMIT 1)"
    )
    _sink_clear()
    res = _in_app(
        "import json\nfrom src.artifacts.usage_telemetry import run_daily\nprint(json.dumps(run_daily(), default=str))"
    )
    assert res["status"] == "ok" and res["queued"] >= 1, res
    yesterday = (datetime.now(UTC) - timedelta(days=1)).date().isoformat()
    assert res["day"] == yesterday
    _flush_all()
    daily = [r["attrs"] for r in _records_for(art_id) if r["attrs"]["event.name"] == "agnes.artifact.usage.daily"]
    assert len(daily) == 1, daily
    d = daily[0]
    assert d["agnes.usage.day"] == yesterday
    assert d["agnes.usage.opens"] == 1
    assert d["agnes.usage.unique_users"] == 1
    assert d["agnes.usage.anonymous_opens"] == 0
    assert d["agnes.usage.comments"] >= 1
    assert d["agnes.usage.users"] == [_DEV_EMAIL]


# ---------------------------------------------------------------------------
# (d) Expiry reminders -> webhook (+ telemetry lifecycle event)
# ---------------------------------------------------------------------------


def test_d_expiry_reminder_reaches_the_webhook(api, configured):
    art = _create_artifact(api, title="E2E expiry reminder", markdown="# Expiring\n\nSoon out of date.")
    expires = (datetime.now(UTC) + timedelta(days=3)).replace(microsecond=0).isoformat()
    resp = api.patch(
        f"/api/artifacts/{art['id']}",
        json={"status": "final", "expires_at": expires, "expiry_reminder_days": 7},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["effective_expiry_reminder_days"] == 7
    resp = api.post(f"/api/artifacts/{art['id']}/webhooks", json={"url": _SINK_HOOK_URL, "events": ["expiry"]})
    assert resp.status_code == 201, resp.text
    _flush_all()
    _sink_clear()

    res = _in_app(
        "import json\nfrom app.worker.kinds_artifact_expiry import run_expiry_reminders\n"
        "print(json.dumps(run_expiry_reminders({}), default=str))"
    )
    assert res, res

    # The webhook POST rides the `artifact-webhook-deliver` job, which the
    # app's in-process worker picks up.
    deadline = time.monotonic() + 60
    hooks: list[dict] = []
    while time.monotonic() < deadline:
        hooks = _sink_requests("/hook")
        if hooks:
            break
        time.sleep(1)
    assert hooks, "no expiry webhook delivered within 60 s"
    body = hooks[0]["body"]
    assert body["kinds"] == ["expiry.expiring"]
    assert body["expiry_revision"] >= 1
    assert body["expires_at"]
    assert hooks[0]["headers"].get("x-agnes-signature", "").startswith("sha256=")

    # A second run sends nothing more: once per expiry revision.
    _in_app(
        "import json\nfrom app.worker.kinds_artifact_expiry import run_expiry_reminders\n"
        "print(json.dumps(run_expiry_reminders({}), default=str))"
    )
    time.sleep(5)
    assert len(_sink_requests("/hook")) == 1

    _flush_all()
    lifecycle = [r["attrs"] for r in _records_for(art["id"]) if r["attrs"]["event.name"] == "agnes.artifact.lifecycle"]
    assert any(a["agnes.lifecycle.action"] == "expiry.expiring" for a in lifecycle), lifecycle
