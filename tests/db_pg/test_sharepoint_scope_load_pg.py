from __future__ import annotations

import json

import pytest
import sqlalchemy as sa

from app.switches import switch_value

NEW_DRIVE = "b!new"
WALKED_DRIVE = "b!walked"
LIBRARY_DRIVE = "b!library"
SITE_URL = "https://contoso.sharepoint.com/sites/x"
SITE_ID = "contoso.sharepoint.com,site-guid,web-guid"
SCOPES = [
    {"source_scope_id": "folder-new", "drive_id": NEW_DRIVE, "collection_id": "col_new"},
    {"source_scope_id": "folder-walked", "drive_id": WALKED_DRIVE, "collection_id": "col_walked"},
    {"source_scope_id": "contoso.sharepoint.com,site-guid,web-guid", "collection_id": "col_site"},
    {"source_scope_id": "folder-nodrive", "collection_id": "col_nodrive"},
    {"source_scope_id": LIBRARY_DRIVE, "collection_id": "col_library"},
]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def env(state_backend, seeded_app_both, monkeypatch):
    if state_backend != "pg":
        pytest.skip("PG-only")
    monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
    monkeypatch.setattr("src.sharepoint_access.read_model.current", lambda: "document")
    original_switch_value = switch_value
    monkeypatch.setattr(
        "app.switches.switch_value",
        lambda name: True if name == "sharepoint_scope_load" else original_switch_value(name),
    )
    from app.coordination.factory import reset_coordination_for_tests
    from src.db_pg import get_engine
    from src.repositories import sharepoint_acl_repo, source_connections_repo

    source_connections_repo().create(
        id="conn1", name="sp", source_type="sharepoint", config={"tenant_id": "t", "client_id": "c", "scopes": SCOPES}
    )
    sharepoint_acl_repo().ensure_drive("conn1", WALKED_DRIVE, SITE_ID, SITE_URL)
    with get_engine().begin() as conn:
        conn.execute(sa.text("UPDATE sp_drives SET delta_synced_at = now() WHERE drive_id = :d"), {"d": WALKED_DRIVE})
    reset_coordination_for_tests()
    return seeded_app_both


def _load(env, scope_id: str):
    return env["client"].post(
        "/api/admin/sharepoint/connections/conn1/scopes/load",
        json={"scope_id": scope_id},
        headers=_auth(env["admin_token"]),
    )


def _queued_jobs() -> list[tuple[str, dict]]:
    from src.db_pg import get_engine

    with get_engine().connect() as conn:
        rows = conn.execute(sa.text("SELECT kind, payload_json FROM jobs WHERE status = 'queued' ORDER BY id"))
        return [(kind, payload if isinstance(payload, dict) else json.loads(payload)) for kind, payload in rows]


def test_loading_a_scope_walks_only_its_drive_and_repeating_it_queues_nothing_new(env):
    first = _load(env, "folder-new")
    assert first.status_code == 202, first.text
    assert first.json()["status"] == "started" and first.json()["drive_id"] == NEW_DRIVE
    assert not first.json()["deduped"]
    jobs = _queued_jobs()
    assert [kind for kind, _ in jobs] == ["sp-acl-walk"]
    assert jobs[0][1]["drive_id"] == NEW_DRIVE and jobs[0][1]["first_listing"] is True
    again = _load(env, "folder-new")
    assert again.status_code == 202 and again.json()["deduped"] and again.json()["job_id"] == first.json()["job_id"]
    assert len(_queued_jobs()) == 1
    assert _load(env, LIBRARY_DRIVE).json()["drive_id"] == LIBRARY_DRIVE


def test_loading_a_scope_on_a_walked_drive_queues_nothing(env):
    resp = _load(env, "folder-walked")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "status": "drive_already_managed",
        "drive_id": WALKED_DRIVE,
        "job_id": None,
        "deduped": False,
    }
    assert _queued_jobs() == []


def _refusal(env, scope_id: str) -> tuple[int, str]:
    resp = _load(env, scope_id)
    return resp.status_code, resp.json()["detail"]["error"]


def test_a_scope_load_is_refused_for_an_unknown_scope_a_site_scope_no_drive_a_plain_walk_and_collection_mode(
    env, monkeypatch
):
    from connectors.sharepoint.access import jobs

    monkeypatch.setattr("app.switches.switch_value", lambda name: False)
    assert _refusal(env, "folder-new") == (404, "scope_load_disabled")
    monkeypatch.setattr("app.switches.switch_value", lambda name: name == "sharepoint_scope_load")
    assert _refusal(env, "nope") == (404, "scope_not_found")
    assert _refusal(env, SCOPES[2]["source_scope_id"]) == (422, "site_scope")
    assert _refusal(env, "folder-nodrive") == (422, "no_drive")
    jobs.enqueue_walk("conn1", NEW_DRIVE)
    assert _refusal(env, "folder-new") == (409, "walk_in_progress")
    monkeypatch.setattr("src.sharepoint_access.read_model.current", lambda: "collection")
    assert _refusal(env, "folder-new") == (409, "not_document_mode")
