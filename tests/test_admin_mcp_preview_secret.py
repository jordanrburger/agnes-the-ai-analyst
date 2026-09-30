from __future__ import annotations

import json

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from connectors.mcp import client as mcp_client
from connectors.mcp import extractor as mcp_extractor
from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository

SECRET = "typed-secret-value-123"
URL = "https://mcp.vendor.example/mcp"


def _post(seeded_app, **over):
    body = {"transport": "http", "url": URL, "auth_method": "bearer"}
    body.update(over)
    return seeded_app["client"].post(
        "/api/admin/mcp-sources/preview-introspect",
        headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        json=body,
    )


@pytest.fixture
def probe(monkeypatch):
    seen = {}

    async def fake(row, *, caller_user_id=None):
        seen["row"] = dict(row)
        seen["caller"] = caller_user_id
        seen["cred"] = mcp_client.resolve_source_credential(row, caller_user_id=caller_user_id)
        return [{"name": "t", "description": "", "input_schema": {}, "read_only": True}]

    monkeypatch.setattr(mcp_extractor, "introspect_source_async", fake)
    return seen


@pytest.fixture
def audited(monkeypatch):
    calls = []
    import app.api.admin_mcp as mod

    monkeypatch.setattr(mod, "_audit", lambda *a, **k: calls.append((a[1:], k)))
    return calls


def test_typed_secret_is_used_for_the_dial(seeded_app, probe, audited):
    r = _post(seeded_app, secret_value=SECRET)
    assert r.status_code == 200, r.text
    assert probe["cred"] == (SECRET, "preview")
    assert SECRET not in r.text


def test_secret_not_in_audit_and_not_persisted(seeded_app, probe, audited):
    r = _post(seeded_app, secret_value=SECRET)
    assert r.status_code == 200, r.text
    assert audited and SECRET not in json.dumps(audited, default=str)
    conn = get_system_db()
    try:
        assert MCPSourceRepository(conn).list_all() == []
    finally:
        conn.close()


def test_no_typed_secret_means_no_preview_credential(seeded_app, probe, audited):
    assert _post(seeded_app).status_code == 200
    assert probe["cred"][1] != "preview"


def test_upstream_error_echoing_the_secret_is_redacted(seeded_app, monkeypatch, audited):
    async def boom(row, *, caller_user_id=None):
        raise RuntimeError(f"401 for Authorization: Bearer {SECRET}")

    monkeypatch.setattr(mcp_extractor, "introspect_source_async", boom)
    r = _post(seeded_app, secret_value=SECRET)
    assert r.status_code == 502
    assert SECRET not in r.text


def test_echoed_basic_and_base64_credentials_are_redacted(seeded_app, monkeypatch, audited):
    import base64

    basic = base64.b64encode(f"user:{SECRET}".encode()).decode()
    plain = base64.b64encode(SECRET.encode()).decode()

    async def boom(row, *, caller_user_id=None):
        raise RuntimeError(f"bad Authorization: Basic {basic} and {plain}")

    monkeypatch.setattr(mcp_extractor, "introspect_source_async", boom)
    r = _post(seeded_app, secret_value=SECRET)
    assert r.status_code == 502
    assert basic not in r.text and plain not in r.text and SECRET not in r.text
