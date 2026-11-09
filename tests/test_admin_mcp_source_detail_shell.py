from __future__ import annotations

from tests._page_refusal import refused_with


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _register(source_id: str = "src_page") -> str:
    from src.repositories import mcp_sources_repo

    mcp_sources_repo().upsert(id=source_id, name="page_src", transport="http", url="https://mcp.example.com/mcp")
    return f"/admin/mcp-sources/{source_id}"


def test_the_source_page_serves_the_spa_shell(seeded_app):
    resp = seeded_app["client"].get(_register(), headers=_auth(seeded_app["admin_token"]))
    assert resp.status_code == 200
    assert 'id="agnes-spa"' in resp.text


def test_the_source_page_is_refused_to_a_non_admin(seeded_app):
    resp = seeded_app["client"].get(_register(), headers=_auth(seeded_app["analyst_token"]))
    assert resp.status_code != 200


def test_a_missing_source_is_not_found(seeded_app):
    client, admin = seeded_app["client"], _auth(seeded_app["admin_token"])
    assert refused_with(client, "/admin/mcp-sources/does-not-exist", headers=admin) == 404
