"""GET /api/library/{kind}/{item_id} — the detail model the web hero renders
(spec §5.1 `show`, §3.3 detail sheet fields)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime

import pytest

from app.auth.jwt import create_access_token


@pytest.fixture
def client(tmp_path, monkeypatch, seeded_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    for name in ("Fixture Collection One",):
        r = seeded_app["client"].post(
            "/api/collections",
            json={"name": name},
            headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
        )
        assert r.status_code == 201, r.text
    return seeded_app


def _mint_agent_pat(user_id: str, email: str, agent_id: str) -> str:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id=user_id, email=email, token_id=token_id, typ="agent_pat", extra_claims={"agent_id": agent_id}
    )
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="test-agent-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        agent_id=agent_id,
    )
    return jwt_token


def _seed_curated_grant(*, user_id: str, marketplace: str, plugin: str) -> None:
    """Mirror of tests/test_marketplace_api.py's helper of the same name —
    a curated plugin row + a resource_grants row for the caller's group."""
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    try:
        existing = conn.execute("SELECT 1 FROM marketplace_registry WHERE id = ?", [marketplace]).fetchone()
        if not existing:
            conn.execute(
                "INSERT INTO marketplace_registry (id, name, url, registered_at) VALUES (?, ?, ?, ?)",
                [marketplace, marketplace.upper(), f"https://example.test/{marketplace}.git", datetime.now(UTC)],
            )
        meta = {"name": plugin, "version": "1.2.0", "description": "desc"}
        conn.execute(
            "INSERT INTO marketplace_plugins "
            "(marketplace_id, name, description, version, category, raw, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            [marketplace, plugin, meta["description"], meta["version"], None, json.dumps(meta), datetime.now(UTC)],
        )
        gid = UserGroupsRepository(conn).create(name=f"G-{user_id}-{marketplace}-{plugin}")["id"]
        UserGroupMembersRepository(conn).add_member(user_id, gid, source="admin")
        ResourceGrantsRepository(conn).create(
            group_id=gid, resource_type="marketplace_plugin", resource_id=f"{marketplace}/{plugin}"
        )
    finally:
        conn.close()


def _rows(listing: dict) -> list[dict]:
    return [r for t in listing["tabs"] for s in t["sections"] for r in s["rows"]]


def test_unknown_kind_is_a_typed_404_with_a_hint(client):
    r = client["client"].get("/api/library/nonesuch/x", headers={"Authorization": f"Bearer {client['analyst_token']}"})
    assert r.status_code == 404
    body = r.json()["detail"]
    assert body["error"] == "not_found"
    assert "agnes library list" in body["message"]


def test_unknown_id_of_a_known_kind_is_also_not_found(client):
    r = client["client"].get(
        "/api/library/data_package/does-not-exist",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "not_found"


def test_detail_carries_the_row_and_the_access_block(client):
    listing = (
        client["client"].get("/api/library", headers={"Authorization": f"Bearer {client['analyst_token']}"}).json()
    )
    rows = _rows(listing)
    assert rows, "fixture must produce at least one Library row"
    row = rows[0]
    r = client["client"].get(
        f"/api/library/{row['kind']}/{row['id']}",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["row"]["key"] == row["key"]
    assert body["access"] == row["access"]
    assert isinstance(body["detail"], dict)


def test_plugin_detail_keeps_the_marketplace_detail_fields(client):
    _seed_curated_grant(user_id="analyst1", marketplace="mkt-x", plugin="alpha")
    r = client["client"].get(
        "/api/library/plugin/mkt-x/alpha",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 200, r.text
    detail = r.json()["detail"]
    for field in ("version", "tagline", "use_cases", "skills", "agents", "commands", "mcps"):
        assert field in detail, f"`agnes marketplace detail` shows {field}; `library show` must not lose it"


def test_hidden_id_is_not_found_never_403(client):
    """A row that exists but this caller cannot reach must 404 exactly like
    a genuinely unknown id — never 403, which would leak that the id names
    something real (spec §5.1's RBAC-hidden-row rule)."""
    _seed_curated_grant(user_id="viewer1", marketplace="mkt-y", plugin="beta")
    r = client["client"].get(
        "/api/library/plugin/mkt-y/beta",
        headers={"Authorization": f"Bearer {client['analyst_token']}"},
    )
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "not_found"


def test_agent_pat_is_refused_401_not_a_scoped_read(client):
    """Same posture as `GET /api/library` (task-2-rereview NEW-1): an agent
    PAT never becomes a scope-intersected `AgentPrincipal`, so it must be
    refused rather than answered with the owner's whole Library."""
    from src.repositories import agents_repo

    agent = agents_repo().get_or_create_default("analyst1")
    token = _mint_agent_pat("analyst1", "analyst@test.com", agent["id"])
    r = client["client"].get("/api/library/data_package/x", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Agent token not valid on this surface"
