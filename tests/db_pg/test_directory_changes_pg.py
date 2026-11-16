from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.auth.jwt import create_access_token

from .test_people_api_pg import _auth, _client, _import, _seed_directory

pytestmark = pytest.mark.pg_only

LONG_AGO = "2000-01-01T00:00:00Z"


def _changes(client, token, **params):
    r = client.get("/api/directory/changes", params={"since": LONG_AGO, **params}, headers=_auth(token))
    assert r.status_code == 200, r.text
    return r.json()["changes"]


def test_derive_logs_who_joined_moved_changed_manager_and_title_and_it_reads_back(tmp_path, monkeypatch, pg_engine):
    client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
    _seed_directory(client, admin_token)
    analyst = create_access_token("analyst1", "analyst@test.com")
    joined = {c["email"] for c in _changes(client, analyst) if c["kind"] == "joined"}
    assert joined == {"admin@test.com", "analyst@test.com", "petra@test.com"}

    r = _import(
        client,
        admin_token,
        [
            {"email": "admin@test.com", "unit_path": ["Finance"], "title": "CFO"},
            {
                "email": "analyst@test.com",
                "unit_path": ["Finance", "Treasury"],
                "manager_email": "petra@test.com",
                "title": "Senior Controller",
            },
            {
                "email": "petra@test.com",
                "unit_path": ["Finance", "Treasury"],
                "manager_email": "admin@test.com",
                "title": "Treasurer",
            },
        ],
    )
    assert r.status_code == 200, r.text
    mine = [
        c for c in _changes(client, analyst, limit=50) if c["email"] == "analyst@test.com" and c["kind"] != "joined"
    ]
    assert {c["kind"] for c in mine} == {"moved", "manager", "title"}
    title = next(c for c in mine if c["kind"] == "title")
    assert (title["before"], title["after"]) == ("Controller", "Senior Controller")
    edited = client.patch(
        "/api/admin/directory/people/analyst@test.com",
        json={"title": "Head Controller", "reason": "promotion"},
        headers=_auth(admin_token),
    )
    assert edited.status_code == 200, edited.text
    latest = next(c for c in _changes(client, analyst) if c["email"] == "analyst@test.com" and c["kind"] == "title")
    assert (latest["after"], latest["source"]) == ("Head Controller", "admin")
    assert [c["email"] for c in _changes(client, analyst, limit=1)] == [_changes(client, analyst)[0]["email"]]
    assert _changes(client, analyst, since=(datetime.now(UTC) + timedelta(days=1)).isoformat()) == []


def test_agents_that_lost_their_owner_are_listed_for_admins_only(tmp_path, monkeypatch, pg_engine):
    import sqlalchemy as sa

    from src.repositories import agents_repo

    client, admin_token = _client(tmp_path, monkeypatch, pg_engine)
    _seed_directory(client, admin_token)
    agents_repo().create(id="ag_gone", owner_user_id="petra1", name="Orphan", slug="orphan", status="ready")
    with pg_engine.begin() as conn:
        conn.execute(sa.text("UPDATE users SET deactivated_at = now(), active = false WHERE id = 'petra1'"))
    analyst = create_access_token("analyst1", "analyst@test.com")
    assert not [c for c in _changes(client, analyst) if c["kind"] == "agent_orphaned"]
    seen = [c for c in _changes(client, admin_token) if c["kind"] == "agent_orphaned"]
    assert [c["after"]["agent_id"] for c in seen] == ["ag_gone"]
