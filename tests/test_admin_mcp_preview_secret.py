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


def test_edit_mode_source_id_uses_the_stored_vault_secret(seeded_app, probe, audited, monkeypatch):
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(id="stored_src", name="stored_src", transport="http", url=URL, auth_method="bearer")
    conn.close()

    class _Vault:
        def get(self, sid):
            return "stored-token" if sid == "stored_src" else None

    import src.repositories as repos

    monkeypatch.setattr(repos, "shared_secrets_repo", lambda: _Vault())
    r = _post(seeded_app, source_id="stored_src")
    assert r.status_code == 200, r.text
    assert probe["cred"] == ("stored-token", "shared")


def _seed_stored(monkeypatch, **over):
    conn = get_system_db()
    fields = {"id": "stored_src", "name": "stored_src", "transport": "http", "url": URL, "auth_method": "bearer"}
    fields.update(over)
    MCPSourceRepository(conn).upsert(**fields)
    conn.close()

    class _Vault:
        def get(self, sid):
            return "stored-token" if sid == "stored_src" else None

    import src.repositories as repos

    monkeypatch.setattr(repos, "shared_secrets_repo", lambda: _Vault())


def test_changed_url_does_not_load_the_stored_secret(seeded_app, probe, audited, monkeypatch):
    _seed_stored(monkeypatch)
    r = _post(seeded_app, source_id="stored_src", url="https://other.vendor.example/mcp")
    assert r.status_code == 400
    assert "secret_required_for_changed_endpoint" in r.text
    assert "row" not in probe


def test_changed_url_with_typed_secret_is_allowed(seeded_app, probe, audited, monkeypatch):
    _seed_stored(monkeypatch)
    r = _post(seeded_app, source_id="stored_src", url="https://other.vendor.example/mcp", secret_value=SECRET)
    assert r.status_code == 200, r.text
    assert probe["cred"] == (SECRET, "preview")


def test_per_user_source_probes_like_the_registered_introspect(seeded_app, probe, audited, monkeypatch):
    _seed_stored(monkeypatch, scope="per_user")
    r = _post(seeded_app, source_id="stored_src")
    assert r.status_code == 200, r.text
    assert probe["caller"] is None
    assert probe["cred"] == ("stored-token", "shared")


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


def test_changed_url_on_unauthenticated_connection_dials_without_credential(seeded_app, probe, audited, monkeypatch):
    _seed_stored(monkeypatch)
    r = _post(seeded_app, source_id="stored_src", url="https://other.vendor.example/mcp", auth_method="none")
    assert r.status_code == 200, r.text
    assert probe["cred"] == (None, "none")


def test_changed_url_on_bearer_connection_without_token_is_400(seeded_app, probe, audited, monkeypatch):
    _seed_stored(monkeypatch, auth_method="bearer")
    r = _post(seeded_app, source_id="stored_src", url="https://other.vendor.example/mcp", auth_method="bearer")
    assert r.status_code == 400


def test_stdio_changed_auth_secret_env_does_not_get_the_stored_token(seeded_app, probe, audited, monkeypatch):
    _seed_stored(monkeypatch, transport="stdio", url=None, command="mcp-server", auth_secret_env="OLD_ENV")
    r = _post(
        seeded_app,
        source_id="stored_src",
        transport="stdio",
        url=None,
        command="mcp-server",
        auth_method="bearer",
        auth_secret_env="NEW_ENV",
    )
    assert r.status_code == 400
    assert "row" not in probe
