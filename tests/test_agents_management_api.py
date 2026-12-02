"""Management API `/api/v1/agents` — CRUD, scope, agent-PAT issuance (Task 5).

Covers `app/api/agents_admin.py`. Auth matrix reference:
docs/superpowers/specs/2026-07-21-agent-profiles-and-agent-api-design.md §2.

Every route requires an interactive session (`require_session_token` already
rejects plain PATs and agent PATs) — ownership is enforced per-{id} route:
non-owner/non-admin -> 404; admin -> GET allowed (read-only governance),
mutations + token minting on a foreign agent -> 403.
"""

from __future__ import annotations

import hashlib
import types
import uuid

import pytest
from fastapi.testclient import TestClient

from app.auth.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_system_agent() -> dict:
    from app.auth.system_users import ensure_memory_curator_user
    from src.repositories import agents_repo

    owner = ensure_memory_curator_user()
    existing = agents_repo().get_by_slug(owner["id"], "memory-curator")
    if existing is not None:
        return existing
    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=owner["id"],
        name="Memory Curator",
        slug="memory-curator",
        description="system-owned profile",
        system_prompt="a system policy",
        plugins_mode="selected",
        connections_mode="selected",
        tables_mode="selected",
        memory_mode="selected",
        memory_write_mode="off",
        status="ready",
    )
    return agents_repo().get_by_id(agent_id)


def _grant_table(user_id: str, table_id: str) -> None:
    """Direct `resource_grants(resource_type='table', ...)` row for
    `user_id` — the write-gate (C2.1) requires a non-admin writer to
    currently hold whatever DATA-authority item (table/data_package/
    collection/connection) they declare in `agent_scope`."""
    from src.db import get_system_db
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    groups = UserGroupsRepository(conn)
    grp = groups.get_by_name("mgmt-test-table-grants") or groups.create(
        name="mgmt-test-table-grants", description="test", created_by="test"
    )
    members = UserGroupMembersRepository(conn)
    if not members.has_membership(user_id, grp["id"]):
        members.add_member(user_id, grp["id"], source="admin", added_by="test")
    grants = ResourceGrantsRepository(conn)
    if not grants.has_grant([grp["id"]], "table", table_id):
        grants.create(
            group_id=grp["id"],
            resource_type="table",
            resource_id=table_id,
            assigned_by="test",
            requirement="required",
        )
    conn.close()


class _AuthedClient:
    """Thin `TestClient` wrapper that injects a bearer token by default, so
    call sites read like `mgmt_client.post(...)` (the task brief's shape)
    while still allowing an explicit `headers=` override for another
    principal (cross-user / admin tests use `mgmt_env["client"]` directly
    instead)."""

    def __init__(self, client: TestClient, token: str):
        self._client = client
        self._token = token

    def _headers(self, headers):
        merged = {"Authorization": f"Bearer {self._token}"}
        if headers:
            merged.update(headers)
        return merged

    def get(self, url, **kw):
        kw["headers"] = self._headers(kw.get("headers"))
        return self._client.get(url, **kw)

    def post(self, url, **kw):
        kw["headers"] = self._headers(kw.get("headers"))
        return self._client.post(url, **kw)

    def put(self, url, **kw):
        kw["headers"] = self._headers(kw.get("headers"))
        return self._client.put(url, **kw)

    def delete(self, url, **kw):
        kw["headers"] = self._headers(kw.get("headers"))
        return self._client.delete(url, **kw)


@pytest.fixture
def mgmt_env(tmp_path, monkeypatch, shared_app):
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    monkeypatch.setenv("JWT_SECRET_KEY", "test-secret-key-minimum-32-characters!!")

    from src.db import SYSTEM_ADMIN_GROUP, get_system_db
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.users import UserRepository

    conn = get_system_db()
    UserRepository(conn).create(id="owner1", email="owner@test.com", name="Owner")
    UserRepository(conn).create(id="other1", email="other@test.com", name="Other")
    UserRepository(conn).create(id="admin1", email="admin@test.com", name="Admin")
    admin_gid = conn.execute("SELECT id FROM user_groups WHERE name = ?", [SYSTEM_ADMIN_GROUP]).fetchone()[0]
    UserGroupMembersRepository(conn).add_member("admin1", admin_gid, source="system_seed")
    conn.close()

    client = TestClient(shared_app)
    return {
        "client": client,
        "owner": {"id": "owner1", "email": "owner@test.com", "token": create_access_token("owner1", "owner@test.com")},
        "other": {"id": "other1", "email": "other@test.com", "token": create_access_token("other1", "other@test.com")},
        "admin": {"id": "admin1", "email": "admin@test.com", "token": create_access_token("admin1", "admin@test.com")},
    }


@pytest.fixture
def mgmt_client(mgmt_env):
    return _AuthedClient(mgmt_env["client"], mgmt_env["owner"]["token"])


@pytest.fixture
def default_agent_id(mgmt_env):
    """The owner's seeded `is_default` agent — all-mode, per spec."""
    from src.repositories import agents_repo

    row = agents_repo().get_or_create_default(mgmt_env["owner"]["id"])
    return row["id"]


@pytest.fixture
def selected_agent_id(mgmt_env):
    from src.repositories import agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=mgmt_env["owner"]["id"],
        name="Selected",
        slug="selected-agent",
        plugins_mode="selected",
        connections_mode="selected",
        tables_mode="selected",
        memory_mode="selected",
    )
    return agent_id


# ---------------------------------------------------------------------------
# Task-brief snippets
# ---------------------------------------------------------------------------


def test_create_defaults_selected(mgmt_client):
    r = mgmt_client.post("/api/v1/agents", json={"name": "Sales", "slug": "sales"})
    assert r.status_code == 201
    body = r.json()
    assert body["plugins_mode"] == "selected" and body["tables_mode"] == "selected"
    assert body["connections_mode"] == "selected" and body["memory_mode"] == "selected"


def test_token_requires_selected_modes(mgmt_client, default_agent_id, selected_agent_id):
    r = mgmt_client.post(f"/api/v1/agents/{default_agent_id}/tokens", json={"name": "t"})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "agent_not_selected_mode"

    r = mgmt_client.post(f"/api/v1/agents/{selected_agent_id}/tokens", json={"name": "t"})
    assert r.status_code == 200 and r.json()["token"].startswith("eyJ")


def test_agent_token_name_is_bounded_plain_text_and_not_blank(mgmt_client, selected_agent_id):
    url = f"/api/v1/agents/{selected_agent_id}/tokens"
    refused = {name: mgmt_client.post(url, json={"name": name}) for name in ("x" * 201, "ci\u202erepo", "a\nb", "\t", "a\u0000b")}
    blank = mgmt_client.post(url, json={"name": "\u200d "})
    accepted = mgmt_client.post(url, json={"name": "  ci \U0001f469\u200d\U0001f4bb  "})

    assert {name: r.status_code for name, r in refused.items()} == dict.fromkeys(refused, 422)
    assert {r.json()["detail"]["code"] for r in refused.values()} == {"invalid_name"}
    assert blank.status_code == 400 and blank.json()["detail"]["code"] == "invalid_name"
    assert accepted.status_code == 200 and accepted.json()["name"] == "ci \U0001f469\u200d\U0001f4bb"


# ---------------------------------------------------------------------------
# Create validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "slug", "code"),
    [
        pytest.param("Bad", "Not_Valid!", "invalid_slug", id="invalid_format"),
        pytest.param("Default-ish", "default", "slug_reserved", id="reserved"),
        pytest.param("Collision", "a7db705e-a711-402a-be8a-db292cb8c880", "invalid_slug", id="uuid_shaped"),
    ],
)
def test_create_refuses_slug(mgmt_client, name, slug, code):
    r = mgmt_client.post("/api/v1/agents", json={"name": name, "slug": slug})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == code


def test_create_with_uuid_shaped_name_does_not_auto_derive_a_colliding_slug(mgmt_client):
    """Same hazard via the auto-derive path (no explicit slug): a name that
    happens to BE a UUID string must not produce that exact slug either."""
    r = mgmt_client.post(
        "/api/v1/agents",
        json={"name": "a7db705e-a711-402a-be8a-db292cb8c880"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["slug"] != "a7db705e-a711-402a-be8a-db292cb8c880"


def test_create_slug_conflict(mgmt_client):
    r1 = mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": "dup"})
    assert r1.status_code == 201
    r2 = mgmt_client.post("/api/v1/agents", json={"name": "B", "slug": "dup"})
    assert r2.status_code == 409


def test_create_slug_conflict_on_tombstoned_slug_hits_db_constraint(mgmt_client):
    """The `get_by_slug` pre-check only matches `deleted_at IS NULL` rows, so
    a tombstoned (soft-deleted) slug reaches `repo.create()` and trips the
    unconditional UNIQUE(owner_user_id, slug) constraint at insert time —
    the exact path the narrowed `except (duckdb.ConstraintException,
    sa_exc.IntegrityError)` in `create_agent` must still remap to 409."""
    created = mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": "tombstoned"}).json()
    d = mgmt_client.delete(f"/api/v1/agents/{created['id']}")
    assert d.status_code == 204

    r = mgmt_client.post("/api/v1/agents", json={"name": "B", "slug": "tombstoned"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "slug_taken"


# ---------------------------------------------------------------------------
# List envelope
# ---------------------------------------------------------------------------


def test_list_envelope_shape(mgmt_client):
    mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": "list-a"})
    r = mgmt_client.get("/api/v1/agents")
    assert r.status_code == 200
    body = r.json()
    assert body["has_more"] is False
    assert body["next_cursor"] is None
    assert isinstance(body["data"], list)
    assert any(a["slug"] == "list-a" for a in body["data"])


# ---------------------------------------------------------------------------
# PUT — slug immutability + normal field updates
# ---------------------------------------------------------------------------


def test_put_slug_immutable(mgmt_client):
    created = mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": "immutable-me"}).json()
    r = mgmt_client.put(f"/api/v1/agents/{created['id']}", json={"slug": "new-slug"})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "slug_immutable"


def test_put_updates_whitelisted_fields(mgmt_client):
    created = mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": "editable"}).json()
    r = mgmt_client.put(
        f"/api/v1/agents/{created['id']}",
        json={"name": "Renamed", "description": "new desc", "model": "claude-x"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Renamed"
    assert body["description"] == "new desc"
    assert body["model"] == "claude-x"


def test_put_assigns_and_unassigns_the_agents_computer(mgmt_client, selected_agent_id, monkeypatch):
    from src.computers import service
    from tests.test_computers_service import FakeClient, FakeRepo, make_settings

    repo = FakeRepo()
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: name == "computers")
    monkeypatch.setattr("src.repositories.computers_repo", lambda: repo)
    monkeypatch.setattr(service, "computers_repo", lambda: repo)
    monkeypatch.setattr(service, "write_audit", lambda **kw: None)
    mine = repo.create("owner1", "Shared", "container", "agnes-computer/1", 2, 4096, 20, False)
    theirs = repo.create("other1", "Theirs", "container", "agnes-computer/1", 2, 4096, 20, False)
    url = f"/api/v1/agents/{selected_agent_id}"
    refused = mgmt_client.put(url, json={"computer": theirs["id"]})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "scope_item_not_accessible"
    assigned = mgmt_client.put(url, json={"computer": mine["id"]})
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["computer"] == mine["id"]
    assert repo.assignment(selected_agent_id)["computer_id"] == mine["id"]
    cleared = mgmt_client.put(url, json={"computer": ""})
    assert cleared.status_code == 200 and cleared.json()["computer"] is None
    assert repo.assignment(selected_agent_id) is None
    monkeypatch.setattr(service, "runner_client", FakeClient)
    at_limit = mgmt_client.put(url, json={"computer": "own"})
    assert at_limit.status_code == 409 and at_limit.json()["detail"]["code"] == "computer_limit_per_owner"
    monkeypatch.setattr(service, "settings", lambda: make_settings(max_per_owner=3))
    renamed = mgmt_client.put(url, json={"name": "Invoice Watch", "computer": "own"})
    assert renamed.status_code == 200, renamed.text
    assert repo.get(renamed.json()["computer"])["name"] == "Invoice Watch"


def test_put_refuses_a_computer_while_computers_are_off(mgmt_client, selected_agent_id, monkeypatch):
    monkeypatch.setattr("src.computers.config.switch_value", lambda name: False)
    url = f"/api/v1/agents/{selected_agent_id}"
    refused = mgmt_client.put(url, json={"computer": "own"})
    assert refused.status_code == 404 and refused.json()["detail"] == "computers_disabled"
    assert mgmt_client.put(url, json={"computer": None}).status_code == 200


# ---------------------------------------------------------------------------
# PUT — mode-value validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "field",
    ["plugins_mode", "connections_mode", "tables_mode", "memory_mode"],
)
def test_put_rejects_invalid_scope_mode_value(mgmt_client, field):
    slug = f"bad-mode-{field}".replace("_", "-")
    created = mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": slug}).json()
    r = mgmt_client.put(f"/api/v1/agents/{created['id']}", json={field: "bogus"})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "invalid_mode"


def test_put_rejects_invalid_memory_write_mode_value(mgmt_client):
    created = mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": "bad-write-mode"}).json()
    r = mgmt_client.put(f"/api/v1/agents/{created['id']}", json={"memory_write_mode": "bogus"})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "invalid_mode"


def test_put_accepts_valid_mode_values(mgmt_client, selected_agent_id):
    r = mgmt_client.put(
        f"/api/v1/agents/{selected_agent_id}",
        json={"plugins_mode": "all", "memory_write_mode": "auto"},
    )
    assert r.status_code == 200
    body = r.json()
    assert body["plugins_mode"] == "all"
    assert body["memory_write_mode"] == "auto"


# ---------------------------------------------------------------------------
# PUT — widen-to-'all' guard against live agent PATs (spec §2)
# ---------------------------------------------------------------------------


def test_put_widen_to_all_rejected_with_live_token(mgmt_client, selected_agent_id):
    mint = mgmt_client.post(f"/api/v1/agents/{selected_agent_id}/tokens", json={"name": "t"})
    assert mint.status_code == 200

    r = mgmt_client.put(f"/api/v1/agents/{selected_agent_id}", json={"plugins_mode": "all"})
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "agent_has_live_tokens"


def test_put_widen_to_all_allowed_after_revoke(mgmt_client, selected_agent_id):
    from src.repositories import access_token_repo

    mint = mgmt_client.post(f"/api/v1/agents/{selected_agent_id}/tokens", json={"name": "t"})
    assert mint.status_code == 200
    token_id = mint.json()["id"]
    access_token_repo().revoke(token_id)

    r = mgmt_client.put(f"/api/v1/agents/{selected_agent_id}", json={"plugins_mode": "all"})
    assert r.status_code == 200
    assert r.json()["plugins_mode"] == "all"


def test_put_narrowing_allowed_with_live_token(mgmt_client, selected_agent_id):
    mint = mgmt_client.post(f"/api/v1/agents/{selected_agent_id}/tokens", json={"name": "t"})
    assert mint.status_code == 200

    r = mgmt_client.put(f"/api/v1/agents/{selected_agent_id}", json={"plugins_mode": "selected"})
    assert r.status_code == 200
    assert r.json()["plugins_mode"] == "selected"


# ---------------------------------------------------------------------------
# DELETE — default-agent guard + PAT revocation
# ---------------------------------------------------------------------------


def test_delete_default_agent_undeletable(mgmt_client, default_agent_id):
    r = mgmt_client.delete(f"/api/v1/agents/{default_agent_id}")
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "default_agent_undeletable"


def test_delete_agent_revokes_its_pats(mgmt_client, mgmt_env, selected_agent_id):
    from app.auth.pat_resolver import resolve_token_to_user

    mint = mgmt_client.post(f"/api/v1/agents/{selected_agent_id}/tokens", json={"name": "t"})
    assert mint.status_code == 200
    token = mint.json()["token"]

    req = types.SimpleNamespace(
        url=types.SimpleNamespace(path="/api/v1/agents/x/chat"),
        headers={},
        client=None,
        state=types.SimpleNamespace(),
    )
    user, reason = resolve_token_to_user(None, token, req)
    assert reason is None and user is not None  # valid before delete

    d = mgmt_client.delete(f"/api/v1/agents/{selected_agent_id}")
    assert d.status_code == 204

    user, reason = resolve_token_to_user(None, token, req)
    assert user is None
    assert reason == "pat_revoked"


# ---------------------------------------------------------------------------
# DELETE — cascade to webhooks + artifacts + blobs (C14, V1b Task 8)
# ---------------------------------------------------------------------------


class _FakeObjectStore:
    def __init__(self, *, raise_on_delete: bool = False) -> None:
        self.deleted_keys: list[str] = []
        self._raise_on_delete = raise_on_delete

    def delete_object(self, key: str) -> None:
        if self._raise_on_delete:
            raise RuntimeError("boom")
        self.deleted_keys.append(key)


def _seed_cascade_fixtures(agent_id: str) -> None:
    from src.repositories import agent_artifacts_repo, agent_webhooks_repo

    agent_webhooks_repo().create(
        id="wh_cascade_1",
        agent_id=agent_id,
        owner_user_id="owner1",
        url="https://hooks.example.com/x",
        secret="s",
        events="job.completed",
    )
    agent_artifacts_repo().create(
        id="art_cascade_1",
        session_id="sess_1",
        agent_id=agent_id,
        owner_user_id="owner1",
        filename="report.csv",
        object_key="agent-artifacts/sess_1/report.csv",
        size_bytes=10,
        content_type="text/csv",
        md5="abc",
    )
    agent_artifacts_repo().create(
        id="art_cascade_2",
        session_id="sess_2",
        agent_id=agent_id,
        owner_user_id="owner1",
        filename="notes.txt",
        object_key="agent-artifacts/sess_2/notes.txt",
        size_bytes=5,
        content_type="text/plain",
        md5="def",
    )


def test_delete_agent_cascades_webhooks_and_artifacts_and_blobs(mgmt_client, selected_agent_id, monkeypatch):
    from src.repositories import agent_artifacts_repo, agent_webhooks_repo

    _seed_cascade_fixtures(selected_agent_id)
    fake_store = _FakeObjectStore()
    monkeypatch.setattr("app.api.agents_admin.object_store", lambda: fake_store)

    r = mgmt_client.delete(f"/api/v1/agents/{selected_agent_id}")

    assert r.status_code == 204
    assert agent_webhooks_repo().list_for_agent(selected_agent_id) == []
    assert agent_artifacts_repo().list_for_agent(selected_agent_id) == []
    assert set(fake_store.deleted_keys) == {
        "agent-artifacts/sess_1/report.csv",
        "agent-artifacts/sess_2/notes.txt",
    }


def test_delete_agent_cascade_survives_blob_delete_failure(mgmt_client, selected_agent_id, monkeypatch):
    """A single object-store DELETE failure must not orphan the agent
    half-deleted or block the request — best-effort per C14."""
    from src.repositories import agent_artifacts_repo, agent_webhooks_repo

    _seed_cascade_fixtures(selected_agent_id)
    monkeypatch.setattr("app.api.agents_admin.object_store", lambda: _FakeObjectStore(raise_on_delete=True))

    r = mgmt_client.delete(f"/api/v1/agents/{selected_agent_id}")

    assert r.status_code == 204
    assert agent_webhooks_repo().list_for_agent(selected_agent_id) == []
    assert agent_artifacts_repo().list_for_agent(selected_agent_id) == []


def test_delete_agent_cascade_noop_when_object_store_unconfigured(mgmt_client, selected_agent_id, monkeypatch):
    from src.repositories import agent_artifacts_repo, agent_webhooks_repo

    _seed_cascade_fixtures(selected_agent_id)
    monkeypatch.setattr("app.api.agents_admin.object_store", lambda: None)

    r = mgmt_client.delete(f"/api/v1/agents/{selected_agent_id}")

    assert r.status_code == 204
    assert agent_webhooks_repo().list_for_agent(selected_agent_id) == []
    assert agent_artifacts_repo().list_for_agent(selected_agent_id) == []


def test_delete_agent_cascade_noop_with_no_resources(mgmt_client, selected_agent_id, monkeypatch):
    """An agent with no webhooks/artifacts deletes cleanly — the cascade
    must not assume at least one row exists."""
    fake_store = _FakeObjectStore()
    monkeypatch.setattr("app.api.agents_admin.object_store", lambda: fake_store)

    r = mgmt_client.delete(f"/api/v1/agents/{selected_agent_id}")

    assert r.status_code == 204
    assert fake_store.deleted_keys == []


def test_get_after_delete_is_404(mgmt_client):
    created = mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": "to-delete"}).json()
    d = mgmt_client.delete(f"/api/v1/agents/{created['id']}")
    assert d.status_code == 204
    r = mgmt_client.get(f"/api/v1/agents/{created['id']}")
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------


def test_scope_put_validates_item_type(mgmt_client):
    created = mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": "scoped"}).json()
    r = mgmt_client.put(
        f"/api/v1/agents/{created['id']}/scope",
        json={"items": [{"item_type": "bogus", "item_id": "x"}]},
    )
    assert r.status_code == 400


def test_scope_put_success(mgmt_client):
    from src.repositories import agents_repo

    _grant_table("owner1", "t1")
    created = mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": "scoped-2"}).json()
    r = mgmt_client.put(
        f"/api/v1/agents/{created['id']}/scope",
        json={"items": [{"item_type": "plugin", "item_id": "p1"}, {"item_type": "table", "item_id": "t1"}]},
    )
    assert r.status_code == 200
    stored = agents_repo().get_scope(created["id"])
    pairs = {(s["item_type"], s["item_id"]) for s in stored}
    assert ("plugin", "p1") in pairs
    assert ("table", "t1") in pairs
    # `granted_by` is a PG-only column (C2.1, A3 ratchet) — its persistence
    # is pinned by tests/db_pg/test_agents_contract.py, not here (this suite
    # runs against the DuckDB-backed test app, where it is always None).


def test_agent_detail_includes_scope_items(mgmt_client):
    """GET detail carries the scope list so callers (the CLI replace-not-merge
    warning) can see what a scope PUT would drop."""
    created = mgmt_client.post("/api/v1/agents", json={"name": "S", "slug": "detail-scope"}).json()
    mgmt_client.put(
        f"/api/v1/agents/{created['id']}/scope",
        json={"items": [{"item_type": "slack_channel", "item_id": "C42"}, {"item_type": "plugin", "item_id": "p9"}]},
    )
    detail = mgmt_client.get(f"/api/v1/agents/{created['id']}").json()
    pairs = {(s["item_type"], s["item_id"]) for s in detail["scope"]}
    assert ("slack_channel", "C42") in pairs
    assert ("plugin", "p9") in pairs


def test_scope_put_accepts_slack_channel_binding(mgmt_client):
    from src.repositories import agents_repo

    created = mgmt_client.post("/api/v1/agents", json={"name": "R", "slug": "router-1"}).json()
    r = mgmt_client.put(
        f"/api/v1/agents/{created['id']}/scope",
        json={"items": [{"item_type": "slack_channel", "item_id": "C123"}]},
    )
    assert r.status_code == 200
    hit = agents_repo().agent_for_scope_item("slack_channel", "C123")
    assert hit is not None and hit["id"] == created["id"]


def test_scope_put_slack_channel_refused_on_all_all_agent(mgmt_client, default_agent_id):
    """An all-'all' (passthrough) agent cannot hold a binding — its routed
    turns would ride the owner's plain identity via the broker's
    passthrough optimization."""
    r = mgmt_client.put(
        f"/api/v1/agents/{default_agent_id}/scope",
        json={"items": [{"item_type": "slack_channel", "item_id": "C_ALLALL"}]},
    )
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "binding_requires_selected_scope"


def test_widening_bound_agent_to_all_all_is_refused(mgmt_client):
    """The after-the-fact widen must be caught too: binding first, then
    setting every mode to 'all', would land channel turns on the owner's
    plain identity."""
    created = mgmt_client.post("/api/v1/agents", json={"name": "W", "slug": "widen-bound"}).json()
    assert (
        mgmt_client.put(
            f"/api/v1/agents/{created['id']}/scope",
            json={"items": [{"item_type": "slack_channel", "item_id": "C_WIDEN"}]},
        ).status_code
        == 200
    )
    r = mgmt_client.put(
        f"/api/v1/agents/{created['id']}",
        json={"plugins_mode": "all", "connections_mode": "all", "tables_mode": "all", "memory_mode": "all"},
    )
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "agent_has_slack_binding"
    # Widening only SOME modes stays allowed.
    r2 = mgmt_client.put(f"/api/v1/agents/{created['id']}", json={"plugins_mode": "all"})
    assert r2.status_code == 200


def test_scope_put_slack_channel_conflict_409(mgmt_client):
    """One agent per channel: binding a channel already held by another
    non-deleted agent is refused with a pointer at the holder."""
    a1 = mgmt_client.post("/api/v1/agents", json={"name": "R1", "slug": "router-a"}).json()
    a2 = mgmt_client.post("/api/v1/agents", json={"name": "R2", "slug": "router-b"}).json()
    ok = mgmt_client.put(
        f"/api/v1/agents/{a1['id']}/scope",
        json={"items": [{"item_type": "slack_channel", "item_id": "C777"}]},
    )
    assert ok.status_code == 200
    conflict = mgmt_client.put(
        f"/api/v1/agents/{a2['id']}/scope",
        json={"items": [{"item_type": "slack_channel", "item_id": "C777"}]},
    )
    assert conflict.status_code == 409
    detail = conflict.json()["detail"]
    assert detail["code"] == "slack_channel_taken"
    assert "router-a" in detail["message"]


def test_scope_put_slack_channel_re_put_same_agent_is_idempotent(mgmt_client):
    a1 = mgmt_client.post("/api/v1/agents", json={"name": "R", "slug": "router-idem"}).json()
    for _ in range(2):
        r = mgmt_client.put(
            f"/api/v1/agents/{a1['id']}/scope",
            json={"items": [{"item_type": "slack_channel", "item_id": "C555"}]},
        )
        assert r.status_code == 200


def test_scope_put_slack_channel_freed_by_soft_delete(mgmt_client):
    """Deleting the holder frees the channel for rebinding."""
    a1 = mgmt_client.post("/api/v1/agents", json={"name": "R1", "slug": "router-del"}).json()
    a2 = mgmt_client.post("/api/v1/agents", json={"name": "R2", "slug": "router-new"}).json()
    assert (
        mgmt_client.put(
            f"/api/v1/agents/{a1['id']}/scope",
            json={"items": [{"item_type": "slack_channel", "item_id": "C888"}]},
        ).status_code
        == 200
    )
    assert mgmt_client.delete(f"/api/v1/agents/{a1['id']}").status_code in (200, 204)
    assert (
        mgmt_client.put(
            f"/api/v1/agents/{a2['id']}/scope",
            json={"items": [{"item_type": "slack_channel", "item_id": "C888"}]},
        ).status_code
        == 200
    )


def test_scope_put_dedupes_duplicate_items(mgmt_client):
    """A duplicated (item_type, item_id) pair in one request must not 500 on
    the composite PK — it collapses to a single row."""
    from src.repositories import agents_repo

    _grant_table("owner1", "t1")
    created = mgmt_client.post("/api/v1/agents", json={"name": "A", "slug": "scoped-dupe"}).json()
    r = mgmt_client.put(
        f"/api/v1/agents/{created['id']}/scope",
        json={
            "items": [
                {"item_type": "plugin", "item_id": "p1"},
                {"item_type": "plugin", "item_id": "p1"},
                {"item_type": "table", "item_id": "t1"},
            ]
        },
    )
    assert r.status_code == 200
    assert r.json()["items"] == [
        {"item_type": "plugin", "item_id": "p1"},
        {"item_type": "table", "item_id": "t1"},
    ]
    stored = agents_repo().get_scope(created["id"])
    assert sorted((s["item_type"], s["item_id"]) for s in stored) == [("plugin", "p1"), ("table", "t1")]


# ---------------------------------------------------------------------------
# Ownership / admin auth matrix
# ---------------------------------------------------------------------------


def test_cross_user_get_is_404(mgmt_env):
    client = mgmt_env["client"]
    created = client.post(
        "/api/v1/agents", json={"name": "Mine", "slug": "owner-only"}, headers=_auth(mgmt_env["owner"]["token"])
    ).json()
    r = client.get(f"/api/v1/agents/{created['id']}", headers=_auth(mgmt_env["other"]["token"]))
    assert r.status_code == 404


def test_cross_user_delete_is_404(mgmt_env):
    client = mgmt_env["client"]
    created = client.post(
        "/api/v1/agents", json={"name": "Mine", "slug": "owner-only-2"}, headers=_auth(mgmt_env["owner"]["token"])
    ).json()
    r = client.delete(f"/api/v1/agents/{created['id']}", headers=_auth(mgmt_env["other"]["token"]))
    assert r.status_code == 404


def test_admin_can_get_foreign_agent(mgmt_env):
    client = mgmt_env["client"]
    created = client.post(
        "/api/v1/agents", json={"name": "Mine", "slug": "admin-visible"}, headers=_auth(mgmt_env["owner"]["token"])
    ).json()
    r = client.get(f"/api/v1/agents/{created['id']}", headers=_auth(mgmt_env["admin"]["token"]))
    assert r.status_code == 200
    assert r.json()["id"] == created["id"]
    # Review fix round 1, Important 4 (one direction): the card must agree
    # with the 403 `test_admin_cannot_mutate_foreign_agent` below actually
    # gets — an admin looking at an ORDINARY human's foreign agent gets
    # `not_owner`, never `available: True`.
    card = r.json()["card"]
    assert card["management"]["edit"] == {
        "available": False,
        "location": "browser",
        "reason": "not_owner",
        "path": f"/agents?open={created['id']}",
    }
    assert card["management"]["delete"]["available"] is False
    assert card["management"]["delete"]["reason"] == "not_owner"


def test_admin_with_paused_elevation_reads_a_foreign_agent_like_anyone_else(mgmt_env):
    from app.auth.elevation import ELEVATION_COOKIE, PAUSED

    client = mgmt_env["client"]
    created = client.post(
        "/api/v1/agents", json={"name": "Mine", "slug": "paused-admin"}, headers=_auth(mgmt_env["owner"]["token"])
    ).json()
    path = f"/api/v1/agents/{created['id']}"
    admin = _auth(mgmt_env["admin"]["token"])
    stranger = client.get(path, headers=_auth(mgmt_env["other"]["token"]))
    paused = client.get(path, headers={**admin, "Cookie": f"{ELEVATION_COOKIE}={PAUSED}"})
    assert stranger.status_code == 404
    assert (paused.status_code, paused.json()) == (stranger.status_code, stranger.json())
    assert client.get(path, headers=admin).status_code == 200


def test_admin_cannot_post_tokens_for_foreign_agent(mgmt_env):
    from src.repositories import agents_repo

    agent_id = str(uuid.uuid4())
    agents_repo().create(
        id=agent_id,
        owner_user_id=mgmt_env["owner"]["id"],
        name="Owner selected",
        slug="admin-blocked",
        plugins_mode="selected",
        connections_mode="selected",
        tables_mode="selected",
        memory_mode="selected",
    )
    r = mgmt_env["client"].post(
        f"/api/v1/agents/{agent_id}/tokens",
        json={"name": "t"},
        headers=_auth(mgmt_env["admin"]["token"]),
    )
    assert r.status_code == 403


def test_admin_cannot_mutate_foreign_agent(mgmt_env):
    client = mgmt_env["client"]
    created = client.post(
        "/api/v1/agents", json={"name": "Mine", "slug": "admin-no-write"}, headers=_auth(mgmt_env["owner"]["token"])
    ).json()
    r = client.put(
        f"/api/v1/agents/{created['id']}",
        json={"name": "Hijacked"},
        headers=_auth(mgmt_env["admin"]["token"]),
    )
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# Non-interactive credentials are rejected on every route
# ---------------------------------------------------------------------------


def test_plain_pat_rejected_on_management_api(mgmt_env, chat_setup_off):
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(
        user_id=mgmt_env["owner"]["id"], email=mgmt_env["owner"]["email"], token_id=token_id, typ="pat"
    )
    token_hash = hashlib.sha256(jwt_token.encode()).hexdigest()
    access_token_repo().create(
        id=token_id, user_id=mgmt_env["owner"]["id"], name="pat", token_hash=token_hash, prefix=token_id[:8]
    )
    r = mgmt_env["client"].post("/api/v1/agents", json={"name": "A", "slug": "pat-blocked"}, headers=_auth(jwt_token))
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# memory-curator system-owned profile (#1971 Part 1) — a narrow admin-edit
# carve-out over an otherwise-ordinary ownership gate. A regular user's
# agent stays covered by test_admin_cannot_mutate_foreign_agent above; this
# is scoped ONLY to the one profile owned by the memory-curator system user.
# ---------------------------------------------------------------------------


def test_non_admin_cannot_edit_the_seeded_memory_curator_profile(mgmt_env):
    """Ownership rules alone already guarantee this — a non-owner, non-admin
    caller 404s on any {id} route, system-owned or not. No new gate needed
    to prove it; this just pins the property for this specific profile."""
    agent = _seed_system_agent()
    r = mgmt_env["client"].put(
        f"/api/v1/agents/{agent['id']}",
        json={"instructions": "up to no good"},
        headers=_auth(mgmt_env["owner"]["token"]),
    )
    assert r.status_code == 404


def test_admin_can_edit_the_seeded_memory_curator_profile(mgmt_env):
    """The narrow carve-out in `_load_agent`: an admin CAN mutate this one
    system-owned profile, unlike any regular user's agent (see
    test_admin_cannot_mutate_foreign_agent)."""
    agent = _seed_system_agent()
    r = mgmt_env["client"].put(
        f"/api/v1/agents/{agent['id']}",
        json={"instructions": "a retuned detection policy"},
        headers=_auth(mgmt_env["admin"]["token"]),
    )
    assert r.status_code == 200
    assert r.json()["instructions"] == "a retuned detection policy"


def test_admin_can_get_the_seeded_memory_curator_profile(mgmt_env):
    agent = _seed_system_agent()
    r = mgmt_env["client"].get(
        f"/api/v1/agents/{agent['id']}",
        headers=_auth(mgmt_env["admin"]["token"]),
    )
    assert r.status_code == 200
    assert r.json()["slug"] == "memory-curator"


def test_admin_sees_the_memory_curator_carve_out_reflected_in_the_card(mgmt_env):
    """Review fix round 1, Important 4 (the other direction): the card must
    say `available: True` for exactly the mutation the route above proves
    the server actually performs — never `not_owner` for a control the
    admin can in fact use. Pinned against the SAME agent id
    `test_admin_can_edit_the_seeded_memory_curator_profile` mutates, so a
    future change to the carve-out has to keep both in sync."""
    agent = _seed_system_agent()
    r = mgmt_env["client"].get(
        f"/api/v1/agents/{agent['id']}",
        headers=_auth(mgmt_env["admin"]["token"]),
    )
    assert r.status_code == 200
    card = r.json()["card"]
    assert card["management"]["edit"]["available"] is True
    assert card["management"]["edit"]["reason"] is None
    # Not seeded `is_default`, so delete is also available to the admin
    # through this same carve-out.
    assert card["management"]["delete"]["available"] is True


def test_non_admin_sees_no_card_at_all_for_the_seeded_memory_curator_profile(mgmt_env):
    """The carve-out is admin-only: a regular, non-owning caller still 404s
    on the whole row (existence never leaked), matching
    `test_non_admin_cannot_edit_the_seeded_memory_curator_profile`'s PUT."""
    agent = _seed_system_agent()
    r = mgmt_env["client"].get(
        f"/api/v1/agents/{agent['id']}",
        headers=_auth(mgmt_env["owner"]["token"]),
    )
    assert r.status_code == 404


def _user_pat(mgmt_env, surface, principal="owner"):
    from src.repositories import access_token_repo

    user = mgmt_env[principal]
    token_id = str(uuid.uuid4())
    token = create_access_token(user_id=user["id"], email=user["email"], token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user["id"],
        name="settings-pat",
        token_hash=hashlib.sha256(token.encode()).hexdigest(),
        prefix=token_id[:8],
        surface=surface,
    )
    return token


def test_update_accepts_full_surface_user_pat(mgmt_env, selected_agent_id):
    from src.repositories import agents_repo

    token = _user_pat(mgmt_env, "all")
    response = mgmt_env["client"].put(
        f"/api/v1/agents/{selected_agent_id}", json={"tone": "Friendly"}, headers=_auth(token)
    )
    assert response.status_code == 200, response.text
    assert response.json()["tone"] == "Friendly"
    assert agents_repo().get_by_id(selected_agent_id)["tone"] == "Friendly"


def test_update_rejects_stack_surface_pat(mgmt_env, selected_agent_id, chat_setup_off):
    from src.repositories import agents_repo

    before = agents_repo().get_by_id(selected_agent_id)["tone"]
    token = _user_pat(mgmt_env, "stack")
    response = mgmt_env["client"].put(
        f"/api/v1/agents/{selected_agent_id}", json={"tone": "Friendly"}, headers=_auth(token)
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "stack_surface_credential"
    assert "agnes auth import-token" in response.json()["detail"]["message"]
    assert agents_repo().get_by_id(selected_agent_id)["tone"] == before


@pytest.mark.parametrize("principal,expected", [("other", 404), ("admin", 403)])
def test_full_surface_pat_cannot_update_foreign_agent(mgmt_env, selected_agent_id, principal, expected):
    token = _user_pat(mgmt_env, "all", principal)
    response = mgmt_env["client"].put(
        f"/api/v1/agents/{selected_agent_id}", json={"name": "Changed"}, headers=_auth(token)
    )
    assert response.status_code == expected


def test_create_still_rejects_full_surface_pat(mgmt_env, chat_setup_off):
    token = _user_pat(mgmt_env, "all")
    response = mgmt_env["client"].post("/api/v1/agents", json={"name": "Blocked"}, headers=_auth(token))
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "interactive_session_required"


@pytest.mark.parametrize("status", ["scratch", "bogus", "", None])
def test_update_rejects_invalid_status(mgmt_client, selected_agent_id, status):
    from src.repositories import agents_repo

    before = agents_repo().get_by_id(selected_agent_id)["status"]
    response = mgmt_client.put(f"/api/v1/agents/{selected_agent_id}", json={"status": status})
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "invalid_status"
    assert agents_repo().get_by_id(selected_agent_id)["status"] == before


@pytest.mark.parametrize("status", ["bogus", "scratch"])
def test_create_rejects_invalid_status(mgmt_client, status):
    response = mgmt_client.post("/api/v1/agents", json={"name": "Invalid", "status": status})
    assert response.status_code == 400, response.text
    assert response.json()["detail"]["code"] == "invalid_status"


@pytest.mark.parametrize("status", ["draft", "ready"])
def test_create_and_update_accept_valid_status(mgmt_client, status):
    response = mgmt_client.post("/api/v1/agents", json={"name": "Valid", "role": "Answers questions", "status": status})
    assert response.status_code == 201, response.text
    assert response.json()["status"] == status
    agent_id = response.json()["id"]
    other_status = "ready" if status == "draft" else "draft"
    response = mgmt_client.put(f"/api/v1/agents/{agent_id}", json={"status": other_status})
    assert response.status_code == 200, response.text
    assert response.json()["status"] == other_status


@pytest.mark.parametrize("status", [None, "", "  ", " ready "])
def test_create_normalizes_status(mgmt_client, status):
    response = mgmt_client.post("/api/v1/agents", json={"name": "Normalized", "status": status})
    assert response.status_code == 201, response.text
    assert response.json()["status"] == "ready"


def test_update_refuses_draft_status_on_the_default_agent(mgmt_client, default_agent_id):
    response = mgmt_client.put(f"/api/v1/agents/{default_agent_id}", json={"status": "draft"})
    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_status"


def test_update_accepts_ready_status_on_the_default_agent(mgmt_client, default_agent_id):
    response = mgmt_client.put(f"/api/v1/agents/{default_agent_id}", json={"status": "ready"})
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


@pytest.fixture
def chat_setup_off(monkeypatch):
    from app import switches
    from src.agent_chat_setup.switch import SWITCH

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: False if name == SWITCH else real(name))


@pytest.fixture
def chat_setup_on(monkeypatch):
    from app import switches
    from src.agent_chat_setup.switch import SWITCH

    real = switches.switch_value
    monkeypatch.setattr(switches, "switch_value", lambda name: True if name == SWITCH else real(name))


def _connector_token(mgmt_env, principal="owner"):
    from tests.helpers.auth import mint_mcp_oauth_token

    return mint_mcp_oauth_token(mgmt_env[principal]["id"], mgmt_env[principal]["email"])


def _sandbox_token(mgmt_env):
    from app.chat.types import Surface
    from src.repositories import chat_session_repo

    owner = mgmt_env["owner"]
    session_id = chat_session_repo().create_session(user_email=owner["email"], surface=Surface.WEB).id
    return create_access_token(
        owner["id"], owner["email"], extra_claims={"scope": "chat", "chat_session_id": session_id}
    )


@pytest.mark.parametrize("mint", ["stack_pat", "connector"])
def test_a_person_creates_a_ready_agent_by_name_alone(mgmt_env, chat_setup_on, mint):
    from src.repositories import agents_repo

    token = _user_pat(mgmt_env, "stack") if mint == "stack_pat" else _connector_token(mgmt_env)
    named = mgmt_env["client"].post("/api/v1/agents", json={"name": "Pipeline Watch"}, headers=_auth(token))
    unnamed = mgmt_env["client"].post("/api/v1/agents", json={}, headers=_auth(token))
    assert named.status_code == 201, named.text
    assert unnamed.status_code == 201, unnamed.text
    row = agents_repo().get_by_id(named.json()["id"])
    assert (row["owner_user_id"], row["status"], row["name"]) == ("owner1", "ready", "Pipeline Watch")
    assert unnamed.json()["name"].strip()


def test_an_agent_run_cannot_create_an_agent(mgmt_env, chat_setup_on):
    response = mgmt_env["client"].post(
        "/api/v1/agents", json={"name": "Sneaky"}, headers=_auth(_sandbox_token(mgmt_env))
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "sandbox_credential_not_allowed"


def test_a_connector_edits_content_but_not_spending(mgmt_env, selected_agent_id, chat_setup_on):
    from src.repositories import agents_repo

    token = _connector_token(mgmt_env)
    url = f"/api/v1/agents/{selected_agent_id}"
    edited = mgmt_env["client"].put(url, json={"tone": "Friendly"}, headers=_auth(token))
    budget = mgmt_env["client"].put(url, json={"token_budget_monthly": 10**9}, headers=_auth(token))
    foreign = mgmt_env["client"].put(url, json={"tone": "Rude"}, headers=_auth(_connector_token(mgmt_env, "other")))
    copied = mgmt_env["client"].post(f"{url}/duplicate", headers=_auth(token))
    system = _seed_system_agent()
    admin_edit = mgmt_env["client"].put(
        f"/api/v1/agents/{system['id']}", json={"tone": "Rude"}, headers=_auth(_connector_token(mgmt_env, "admin"))
    )
    assert admin_edit.status_code == 403
    assert edited.status_code == 200, edited.text
    assert copied.status_code == 201, copied.text
    assert budget.status_code == 403
    assert budget.json()["detail"]["code"] == "full_surface_credential_required"
    assert foreign.status_code == 404
    row = agents_repo().get_by_id(selected_agent_id)
    assert (row["tone"], row["token_budget_monthly"]) == ("Friendly", None)
    agents_repo().update(selected_agent_id, tables_mode="all")
    owned_before = len(agents_repo().list_for_user(mgmt_env["owner"]["id"]))
    for stack_token in (token, _user_pat(mgmt_env, "stack")):
        wide_copy = mgmt_env["client"].post(f"{url}/duplicate", headers=_auth(stack_token))
        assert wide_copy.status_code == 403, wide_copy.text
        assert wide_copy.json()["detail"]["fields"] == ["tables_mode"]
    assert len(agents_repo().list_for_user(mgmt_env["owner"]["id"])) == owned_before


def test_an_agent_gets_no_plugin_its_creator_cannot_use(mgmt_env, selected_agent_id, chat_setup_on):
    from src.repositories import agents_repo

    token = _user_pat(mgmt_env, "stack")
    before = agents_repo().get_by_id(selected_agent_id)
    created = mgmt_env["client"].post(
        "/api/v1/agents", json={"name": "Wide", "plugins": ["not-yours"]}, headers=_auth(token)
    )
    edited = mgmt_env["client"].put(
        f"/api/v1/agents/{selected_agent_id}",
        json={"name": "Renamed", "plugins": ["not-yours"]},
        headers=_auth(token),
    )
    assert (created.status_code, edited.status_code) == (403, 403)
    assert created.json()["detail"]["code"] == "scope_item_not_accessible"
    after = agents_repo().get_by_id(selected_agent_id)
    assert (after["name"], after["plugins"]) == (before["name"], before["plugins"])
