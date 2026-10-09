from __future__ import annotations

import pytest

pytest.importorskip("mcp", reason="mcp SDK not installed")

from app.api.mcp_oauth_connect import admin_connect_error_message
from src.repositories import mcp_sources_repo


def _seed_source(source_id: str = "src_detail") -> None:
    mcp_sources_repo().upsert(
        id=source_id,
        name="Detail source",
        transport="http",
        url="https://upstream.example.com/mcp",
        auth_method="oauth",
        scope="per_user",
    )


def _get(seeded_app, path: str):
    return seeded_app["client"].get(
        path, headers={"Authorization": f"Bearer {seeded_app['admin_token']}"}
    )


def test_detail_has_no_connect_result_without_a_callback_query(seeded_app):
    _seed_source()
    r = _get(seeded_app, "/api/admin/mcp-sources/src_detail")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["id"] == "src_detail"
    assert body["connect_result"] is None


def test_detail_resolves_a_connect_error_code_to_the_admin_message(seeded_app):
    _seed_source()
    r = _get(seeded_app, "/api/admin/mcp-sources/src_detail?connect_error=as_denied")
    assert r.status_code == 200, r.text
    assert r.json()["connect_result"] == {
        "connected": False,
        "error": admin_connect_error_message("as_denied"),
    }
    assert r.json()["connect_result"]["error"] == "you declined the authorization request"


def test_detail_reports_connected_only_when_a_token_is_stored(seeded_app):
    _seed_source()
    r = _get(seeded_app, "/api/admin/mcp-sources/src_detail?connected=1")
    assert r.status_code == 200, r.text
    assert r.json()["connect_result"] == {"connected": False, "error": ""}


def test_admin_connect_error_message_falls_back_for_unknown_codes():
    assert admin_connect_error_message("") == ""
    assert admin_connect_error_message("no_such_code")
