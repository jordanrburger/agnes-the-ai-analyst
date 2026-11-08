"""MCP source ``name`` must be a safe SQL identifier.

The orchestrator's extract scan validates each ``/data/extracts/<name>``
directory with the STRICT identifier rule (``validate_identifier`` in
``src/identifier_validation.py``) before ATTACHing. A source created with
e.g. a hyphenated name passed the admin API, materialized "successfully",
and then silently never appeared in analytics/catalog — the only signal
was a server-log WARNING ("Rejected unsafe source_name identifier").
These tests pin the fix: the create + rename paths reject unsafe names
up front with an actionable 400, using the same validator the
orchestrator enforces (no second regex to drift).
"""
from __future__ import annotations

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from src.db import get_system_db
from src.repositories.mcp_sources import MCPSourceRepository


def _auth(seeded_app):
    return {"Authorization": f"Bearer {seeded_app['admin_token']}"}


def _create(seeded_app, name):
    return seeded_app["client"].post(
        "/api/admin/mcp-sources",
        headers=_auth(seeded_app),
        json={"name": name, "transport": "http", "url": "https://up.example.com/mcp"},
    )


def test_create_rejects_hyphenated_name(seeded_app):
    r = _create(seeded_app, "keboola-crm")
    assert r.status_code == 400
    detail = r.json()["detail"]
    assert "identifier" in detail and "keboola-crm" in detail


def test_create_rejects_leading_digit_name(seeded_app):
    r = _create(seeded_app, "1crm")
    assert r.status_code == 400


def test_create_accepts_underscore_name(seeded_app):
    r = _create(seeded_app, "keboola_crm")
    assert r.status_code == 201


def test_rename_rejects_unsafe_name(seeded_app):
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id="src_rename", name="safe_name", transport="http",
        url="https://up.example.com/mcp",
    )
    conn.close()
    r = seeded_app["client"].put(
        "/api/admin/mcp-sources/src_rename",
        headers=_auth(seeded_app),
        json={"name": "bad-name"},
    )
    assert r.status_code == 400
    assert "identifier" in r.json()["detail"]


def test_rename_strips_whitespace_before_storing(seeded_app):
    """A padded-but-valid name must be stored STRIPPED — _merge_source_patch
    used to pass the raw payload value through, so ' padded' bypassed the
    identifier check at attach time (the orchestrator rejects it)."""
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id="src_pad", name="old_name", transport="http",
        url="https://up.example.com/mcp",
    )
    conn.close()
    client = seeded_app["client"]
    r = client.put(
        "/api/admin/mcp-sources/src_pad",
        headers=_auth(seeded_app),
        json={"name": "  padded_name  "},
    )
    assert r.status_code == 200
    g = client.get("/api/admin/mcp-sources/src_pad", headers=_auth(seeded_app))
    assert g.json()["name"] == "padded_name"


def test_rename_padded_same_name_stores_clean(seeded_app):
    """' existing_name ' equals the existing name after strip — validation is
    rightly skipped, but the STORED name must stay the clean one."""
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id="src_same", name="same_name", transport="http",
        url="https://up.example.com/mcp",
    )
    conn.close()
    client = seeded_app["client"]
    r = client.put(
        "/api/admin/mcp-sources/src_same",
        headers=_auth(seeded_app),
        json={"name": "  same_name  "},
    )
    assert r.status_code == 200
    g = client.get("/api/admin/mcp-sources/src_same", headers=_auth(seeded_app))
    assert g.json()["name"] == "same_name"


def test_rename_whitespace_only_name_rejected(seeded_app):
    conn = get_system_db()
    MCPSourceRepository(conn).upsert(
        id="src_blank", name="keep_name", transport="http",
        url="https://up.example.com/mcp",
    )
    conn.close()
    r = seeded_app["client"].put(
        "/api/admin/mcp-sources/src_blank",
        headers=_auth(seeded_app),
        json={"name": "   "},
    )
    assert r.status_code == 400


def _display_names_on(monkeypatch):
    import app.api.admin_mcp as admin_mcp

    real = admin_mcp.switch_value
    monkeypatch.setattr(admin_mcp, "switch_value", lambda name: True if name == "mcp_display_names" else real(name))


def _create_display(seeded_app, display_name):
    return seeded_app["client"].post(
        "/api/admin/mcp-sources",
        headers=_auth(seeded_app),
        json={"display_name": display_name, "transport": "http", "url": "https://up.example.com/mcp"},
    )


def test_display_name_only_is_refused_while_switch_off(seeded_app):
    r = _create_display(seeded_app, "Probe Off CRM")
    assert r.status_code == 400


def test_create_derives_identifier_from_display_name(seeded_app, monkeypatch):
    _display_names_on(monkeypatch)
    first = _create_display(seeded_app, "  Derive Probe: CRM!  ")
    second = _create_display(seeded_app, "Derive Probe CRM")
    digit = _create_display(seeded_app, "2026 Derive Probe")
    accented = _create_display(seeded_app, "Účetnictví")
    assert (first.status_code, second.status_code, digit.status_code, accented.status_code) == (201, 201, 201, 201)
    assert first.json()["name"] == "derive_probe_crm"
    assert second.json()["name"] == "derive_probe_crm_2"
    assert digit.json()["name"] == "mcp_2026_derive_probe"
    assert accented.json()["name"] == "ucetnictvi"


def test_renaming_display_name_keeps_identifier(seeded_app, monkeypatch):
    _display_names_on(monkeypatch)
    created = _create_display(seeded_app, "Rename Probe")
    assert created.status_code == 201
    source_id = created.json()["id"]
    client = seeded_app["client"]
    r = client.put(
        f"/api/admin/mcp-sources/{source_id}",
        headers=_auth(seeded_app),
        json={"display_name": "Rename Probe, Renamed"},
    )
    assert r.status_code == 200
    cleared = client.put(f"/api/admin/mcp-sources/{source_id}", headers=_auth(seeded_app), json={"display_name": None})
    assert cleared.status_code == 200
    g = client.get(f"/api/admin/mcp-sources/{source_id}", headers=_auth(seeded_app))
    assert g.json()["name"] == "rename_probe"
