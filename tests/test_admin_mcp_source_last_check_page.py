from __future__ import annotations

import pytest

HOSTILE = '<img src=x onerror="alert(1)">'


def _h(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def source(seeded_app):
    from src.repositories import mcp_sources_repo

    mcp_sources_repo().upsert(id="src_page", name="page_src", transport="http", url="https://mcp.example.com/mcp")
    return seeded_app


def _health(last_check: dict, created_by: dict | None = None):
    def _fields(ids):
        return {sid: {"last_check": last_check, "created_by": created_by} for sid in ids}

    return _fields


def test_the_detail_page_renders_the_last_error_escaped(source, monkeypatch):
    from src import mcp_source_health

    last_check = {
        "available": True,
        "checked_at": "2026-10-08T10:05:00+00:00",
        "outcome": "reachable",
        "ok_at": "2026-10-08T10:05:00+00:00",
        "error": {
            "at": "2026-10-08T10:00:00+00:00",
            "phase": "connect",
            "class": "ConnectError",
            "http_status": None,
            "message": HOSTILE,
        },
    }
    creator = {
        "kind": "agent",
        "id": "a1",
        "display": "buyer",
        "label": None,
        "funded_by": {"id": "u2", "display": "fin@example.com"},
    }
    monkeypatch.setattr(mcp_source_health, "health_fields", _health(last_check, creator))
    r = source["client"].get("/_legacy/admin/mcp-sources/src_page", headers=_h(source["admin_token"]))
    assert r.status_code == 200, r.text
    assert HOSTILE not in r.text
    assert "&lt;img src=x onerror=" in r.text
    assert "Last error (before the latest successful check)" in r.text
    assert "agent buyer (funded by fin@example.com)" in r.text


def test_the_detail_page_says_unavailable_without_postgres(source):
    r = source["client"].get("/_legacy/admin/mcp-sources/src_page", headers=_h(source["admin_token"]))
    assert r.status_code == 200, r.text
    assert "Unavailable — keeping a last check needs Postgres." in r.text
