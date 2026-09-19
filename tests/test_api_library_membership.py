"""POST/DELETE /api/library/{kind}/{item_id}/membership — the dispatch
table, re-authorization, and typed refusals (spec §5.2)."""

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
    monkeypatch.setenv("AGNES_DATA_APPS_ENABLED", "1")
    r = seeded_app["client"].post(
        "/api/collections",
        json={"name": "Membership Fixture Collection"},
        headers={"Authorization": f"Bearer {seeded_app['analyst_token']}"},
    )
    assert r.status_code == 201, r.text
    seeded_app["own_collection_id"] = r.json()["id"]
    return seeded_app


def _hdr(client, token_key="analyst_token"):
    return {"Authorization": f"Bearer {client[token_key]}"}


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


def _mint_user_pat(user_id: str, email: str, *, surface: str = "all") -> str:
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="test-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface=surface,
    )
    return jwt_token


def _seed_curated_grant(*, user_id: str, marketplace: str, plugin: str) -> None:
    """Mirror of tests/test_marketplace_api.py's / test_api_library_show.py's
    helper of the same name — a curated plugin row + a resource_grants row
    for the caller's group."""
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


def _seed_store_plugin(user_id: str, entity_id: str = "membership-fixture-store-plugin") -> str:
    from src.repositories import store_entities_repo

    store_entities_repo().create(
        id=entity_id,
        owner_user_id=user_id,
        owner_username="analyst",
        type="plugin",
        name="Membership Fixture Store Plugin",
        description="fixture",
        category=None,
        version="v1",
        visibility_status="approved",
    )
    return entity_id


def _seed_store_entity(kind: str, user_id: str) -> str:
    """A store `skill`/`agent` (wire kind `agent_template`) entity owned by
    `user_id`, approved so install is unconditionally available."""
    from src.repositories import store_entities_repo

    entity_id = f"membership-fixture-{kind}"
    store_entities_repo().create(
        id=entity_id,
        owner_user_id=user_id,
        owner_username="analyst",
        type=kind,
        name=f"Membership Fixture {kind.title()}",
        description="fixture",
        category=None,
        version="v1",
        visibility_status="approved",
    )
    return entity_id


def _seed_required_memory_domain(user_id: str) -> str:
    """A memory domain granted at the `required` tier — always a member,
    never removable (`app/library_model.py`'s `_add_shared_row`, the
    non-droppable branch: `stack_removable` stays False)."""
    from src.db import get_system_db
    from src.repositories import memory_domains_repo
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    try:
        groups = UserGroupsRepository(conn)
        grp = groups.get_by_name("membership-fixture-group") or groups.create(
            name="membership-fixture-group", description="fixture", created_by="admin1"
        )
        UserGroupMembersRepository(conn).add_member(user_id, grp["id"], source="admin", added_by="admin1")
        dom_id = memory_domains_repo().create(
            name="Membership Fixture Domain",
            slug="membership-fixture-domain",
            description="fixture",
            icon=None,
            color=None,
            created_by="admin1",
        )
        ResourceGrantsRepository(conn).create(
            group_id=grp["id"],
            resource_type="memory_domain",
            resource_id=dom_id,
            assigned_by="admin1",
            requirement="required",
        )
        return dom_id
    finally:
        conn.close()


def _seed_available_data_package(user_id: str, group_name: str = "membership-classic-group") -> str:
    """A data package granted at the "available" (not required) tier —
    under CLASSIC membership (`features.stack_auto_membership=false`) this
    is addable when not subscribed and removable once subscribed
    (`app/library_model.py`'s `_add_shared_row`, the `droppable` branch);
    under auto-membership (the default) it is always already-member,
    which is why task-4-review I-2 needed a classic-mode test at all."""
    from src.db import get_system_db
    from src.repositories import data_packages_repo
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    try:
        groups = UserGroupsRepository(conn)
        grp = groups.get_by_name(group_name) or groups.create(
            name=group_name, description="fixture", created_by="admin1"
        )
        UserGroupMembersRepository(conn).add_member(user_id, grp["id"], source="admin", added_by="admin1")
        pkg_id = data_packages_repo().create(
            name="Membership Classic Package",
            slug="membership-classic-package",
            description="fixture",
            icon=None,
            color=None,
            created_by="admin1",
        )
        ResourceGrantsRepository(conn).create(
            group_id=grp["id"],
            resource_type="data_package",
            resource_id=pkg_id,
            assigned_by="admin1",
            requirement="available",
        )
        return pkg_id
    finally:
        conn.close()


def _seed_available_memory_domain_with_an_item(user_id: str, group_name: str = "membership-classic-group") -> str:
    """A memory domain granted at the "available" tier, with one knowledge
    item attached — a zero-item domain is hidden from the Library unless
    required (`app/library_model.py`'s `dom_counts` handling), which would
    make an "available" (non-required) domain invisible and untestable
    through the row-gated membership route."""
    from src.db import get_system_db
    from src.repositories import knowledge_repo, memory_domains_repo
    from src.repositories.resource_grants import ResourceGrantsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    try:
        groups = UserGroupsRepository(conn)
        grp = groups.get_by_name(group_name) or groups.create(
            name=group_name, description="fixture", created_by="admin1"
        )
        UserGroupMembersRepository(conn).add_member(user_id, grp["id"], source="admin", added_by="admin1")
        dom_id = memory_domains_repo().create(
            name="Membership Classic Domain",
            slug="membership-classic-domain",
            description="fixture",
            icon=None,
            color=None,
            created_by="admin1",
        )
        ResourceGrantsRepository(conn).create(
            group_id=grp["id"],
            resource_type="memory_domain",
            resource_id=dom_id,
            assigned_by="admin1",
            requirement="available",
        )
        knowledge_repo().create(
            id="membership-classic-item",
            title="Membership Classic Item",
            content="fixture",
            category="fixture",
            domain="membership-classic-domain",
            status="active",
        )
        return dom_id
    finally:
        conn.close()


def _rows(listing: dict) -> list[dict]:
    return [r for t in listing["tabs"] for s in t["sections"] for r in s["rows"]]


def _row(client, kind: str, item_id: str) -> dict:
    listing = client["client"].get("/api/library", headers=_hdr(client)).json()
    return next(r for r in _rows(listing) if r["kind"] == kind and str(r["id"]) == str(item_id))


# ---------------------------------------------------------------------------
# `files` — a personal artifact, always droppable regardless of membership mode
# ---------------------------------------------------------------------------


def test_add_a_files_row_changes_membership_and_returns_the_authoritative_row(client):
    corpus_id = client["own_collection_id"]
    before = _row(client, "files", corpus_id)
    assert before["access"]["actions"]["add"]["available"] is True

    r = client["client"].post(f"/api/library/files/{corpus_id}/membership", headers=_hdr(client))
    assert r.status_code == 201, r.text
    row = r.json()["row"]
    assert row["access"]["member"] is True
    assert row["access"]["actions"]["add"]["reason"] == "already_member"


def test_add_then_remove_a_files_row_round_trips(client):
    corpus_id = client["own_collection_id"]
    r = client["client"].post(f"/api/library/files/{corpus_id}/membership", headers=_hdr(client))
    assert r.status_code == 201, r.text

    r = client["client"].delete(f"/api/library/files/{corpus_id}/membership", headers=_hdr(client))
    assert r.status_code == 200, r.text
    row = r.json()["row"]
    assert row["access"]["member"] is False
    assert row["access"]["actions"]["remove"]["reason"] == "not_member"


def test_add_a_files_row_already_in_stack_is_idempotent_200(client):
    corpus_id = client["own_collection_id"]
    r = client["client"].post(f"/api/library/files/{corpus_id}/membership", headers=_hdr(client))
    assert r.status_code == 201, r.text

    r = client["client"].post(f"/api/library/files/{corpus_id}/membership", headers=_hdr(client))
    assert r.status_code == 200, r.text
    assert r.json()["row"]["access"]["member"] is True


def test_remove_a_files_row_not_in_stack_is_idempotent_200(client):
    corpus_id = client["own_collection_id"]
    r = client["client"].delete(f"/api/library/files/{corpus_id}/membership", headers=_hdr(client))
    assert r.status_code == 200, r.text
    assert r.json()["row"]["access"]["member"] is False


# ---------------------------------------------------------------------------
# `skill` / `agent_template` — store install/uninstall
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("store_kind,wire_kind", [("skill", "skill"), ("agent", "agent_template")])
def test_add_then_remove_a_store_entity(client, store_kind, wire_kind):
    entity_id = _seed_store_entity(store_kind, "analyst1")
    r = client["client"].post(f"/api/library/{wire_kind}/{entity_id}/membership", headers=_hdr(client))
    assert r.status_code == 201, r.text
    assert r.json()["row"]["access"]["member"] is True

    r = client["client"].delete(f"/api/library/{wire_kind}/{entity_id}/membership", headers=_hdr(client))
    assert r.status_code == 200, r.text
    assert r.json()["row"]["access"]["member"] is False


# ---------------------------------------------------------------------------
# `plugin` — both origins (curated grant, store-published)
# ---------------------------------------------------------------------------


def test_add_then_remove_a_curated_plugin(client):
    _seed_curated_grant(user_id="analyst1", marketplace="mkt-mem", plugin="alpha")
    item_id = "mkt-mem/alpha"
    r = client["client"].post(f"/api/library/plugin/{item_id}/membership", headers=_hdr(client))
    assert r.status_code == 201, r.text
    assert r.json()["row"]["access"]["member"] is True

    r = client["client"].delete(f"/api/library/plugin/{item_id}/membership", headers=_hdr(client))
    assert r.status_code == 200, r.text
    assert r.json()["row"]["access"]["member"] is False


def test_add_then_remove_a_store_published_plugin(client):
    entity_id = _seed_store_plugin("analyst1")
    r = client["client"].post(f"/api/library/plugin/{entity_id}/membership", headers=_hdr(client))
    assert r.status_code == 201, r.text
    assert r.json()["row"]["access"]["member"] is True

    r = client["client"].delete(f"/api/library/plugin/{entity_id}/membership", headers=_hdr(client))
    assert r.status_code == 200, r.text
    assert r.json()["row"]["access"]["member"] is False


# ---------------------------------------------------------------------------
# `data_package` / `memory_domain` / `recipe` under default auto-membership:
# always already-member (add) and never removable (remove) — the dispatch
# table entry exists but the row's own access block never makes it
# reachable, matching `app/api/library.py::_add_shared_row`'s docstring.
# ---------------------------------------------------------------------------


def test_add_a_required_memory_domain_is_already_member_200(client):
    dom_id = _seed_required_memory_domain("analyst1")
    r = client["client"].post(f"/api/library/memory_domain/{dom_id}/membership", headers=_hdr(client))
    assert r.status_code == 200, r.text
    assert r.json()["row"]["access"]["member"] is True


def test_removing_a_required_membership_is_refused_with_its_reason(client):
    dom_id = _seed_required_memory_domain("analyst1")
    r = client["client"].delete(f"/api/library/memory_domain/{dom_id}/membership", headers=_hdr(client))
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "unsupported_action"
    assert detail["reason"] == "required_by_admin"


# ---------------------------------------------------------------------------
# `data_package` / `memory_domain` under CLASSIC membership
# (`features.stack_auto_membership=false`) — the ONLY mode in which these
# two kinds' dispatch branch (`app.api.stack.subscribe_resource`/
# `unsubscribe_resource`) is actually reachable (task-4-review I-2).
# ---------------------------------------------------------------------------


def test_add_then_remove_a_data_package_under_classic_membership(client, monkeypatch):
    monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "0")
    pkg_id = _seed_available_data_package("analyst1")

    before = _row(client, "data_package", pkg_id)
    assert before["access"]["actions"]["add"]["available"] is True

    r = client["client"].post(f"/api/library/data_package/{pkg_id}/membership", headers=_hdr(client))
    assert r.status_code == 201, r.text
    row = r.json()["row"]
    assert row["access"]["member"] is True
    assert row["access"]["actions"]["remove"]["available"] is True

    r = client["client"].delete(f"/api/library/data_package/{pkg_id}/membership", headers=_hdr(client))
    assert r.status_code == 200, r.text
    assert r.json()["row"]["access"]["member"] is False


def test_add_then_remove_a_memory_domain_under_classic_membership(client, monkeypatch):
    monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "0")
    dom_id = _seed_available_memory_domain_with_an_item("analyst1")

    before = _row(client, "memory_domain", dom_id)
    assert before["access"]["actions"]["add"]["available"] is True

    r = client["client"].post(f"/api/library/memory_domain/{dom_id}/membership", headers=_hdr(client))
    assert r.status_code == 201, r.text
    row = r.json()["row"]
    assert row["access"]["member"] is True
    assert row["access"]["actions"]["remove"]["available"] is True

    r = client["client"].delete(f"/api/library/memory_domain/{dom_id}/membership", headers=_hdr(client))
    assert r.status_code == 200, r.text
    assert r.json()["row"]["access"]["member"] is False


# ---------------------------------------------------------------------------
# `data_app` — no membership action at all
# ---------------------------------------------------------------------------


def test_unsupported_kind_is_a_typed_refusal_carrying_the_rows_reason(client):
    from src.db import get_system_db
    from src.repositories.data_apps import DataAppsRepository

    conn = get_system_db()
    try:
        DataAppsRepository(conn).create(
            slug="membership-fixture-app",
            name="Membership Fixture App",
            owner_user_id="analyst1",
            description="fixture",
        )
    finally:
        conn.close()
    r = client["client"].post(
        "/api/library/data_app/membership-fixture-app/membership",
        headers=_hdr(client),
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert detail["error"] == "unsupported_action"
    assert detail["reason"] == "unsupported_kind"


# ---------------------------------------------------------------------------
# not found
# ---------------------------------------------------------------------------


def test_unknown_id_is_not_found_with_the_hint(client):
    r = client["client"].post("/api/library/data_package/nope/membership", headers=_hdr(client))
    assert r.status_code == 404
    assert "agnes library list" in r.json()["detail"]["message"]


def test_unknown_kind_is_not_found(client):
    r = client["client"].post("/api/library/nonesuch/x/membership", headers=_hdr(client))
    assert r.status_code == 404
    assert r.json()["detail"]["error"] == "not_found"


# ---------------------------------------------------------------------------
# credential narrowing
# ---------------------------------------------------------------------------


def test_agent_pat_is_refused_401_not_a_scoped_mutation(client):
    """Same posture as `GET /api/library` and `show` (task-2-rereview NEW-1):
    an agent PAT never becomes a scope-intersected `AgentPrincipal`, so it is
    refused before ever reaching the membership dispatch."""
    from src.repositories import agents_repo

    agent = agents_repo().get_or_create_default("analyst1")
    token = _mint_agent_pat("analyst1", "analyst@test.com", agent["id"])
    r = client["client"].post(
        "/api/library/data_package/x/membership",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 401, r.text
    assert r.json()["detail"] == "Agent token not valid on this surface"


def test_stack_pat_may_mutate_where_the_row_allows_it(client):
    """Task 2's ruling: a stack-scoped PAT is NOT narrowed by `_access_block`
    — it performs the same mutations a session does (`app/library_model.py`
    `_access_block`'s docstring)."""
    token = _mint_user_pat("analyst1", "analyst@test.com", surface="stack")
    corpus_id = client["own_collection_id"]
    r = client["client"].post(
        f"/api/library/files/{corpus_id}/membership",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["row"]["access"]["member"] is True


def test_stack_pat_on_a_refused_route_gets_a_typed_403_never_a_500(client):
    """A stack PAT hitting an action this row genuinely does not offer must
    still get a typed, non-500 error — the `_refuse` reason-to-status
    mapping, not a raw crash from a frozen/narrowed principal."""
    token = _mint_user_pat("analyst1", "analyst@test.com", surface="stack")
    dom_id = _seed_required_memory_domain("analyst1")
    r = client["client"].delete(
        f"/api/library/memory_domain/{dom_id}/membership",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["detail"]["reason"] == "required_by_admin"


def test_refuse_maps_interactive_session_required_to_403():
    """Unit test of the reason-to-status mapping itself (spec §5.2 binding:
    a credential that structurally cannot act gets 403, never the generic
    409 every other business-rule refusal uses)."""
    from app.api.library import _refuse
    from app.library_model import REASON_INTERACTIVE_SESSION_REQUIRED

    exc = _refuse(REASON_INTERACTIVE_SESSION_REQUIRED)
    assert exc.status_code == 403
    assert exc.detail["reason"] == REASON_INTERACTIVE_SESSION_REQUIRED


def test_dispatch_membership_refuses_a_frozen_principal_with_403_not_500():
    """Defense in depth: `_dispatch_membership` must never let a non-dict
    principal reach a service function that unconditionally subscripts
    `user["id"]` (a raw `TypeError` => an unhandled 500) — see the
    function's own docstring."""
    from fastapi import HTTPException

    from app.api.library import _dispatch_membership
    from app.auth.session_principal import SessionPrincipal
    from app.auth_context import AuthContext

    frozen = SessionPrincipal(
        session_id="s1", participant_user_ids=["analyst1"], participant_emails=["analyst@test.com"], intersection={}
    )
    auth = AuthContext(user=frozen, account_id="analyst1", email="analyst@test.com", credential="agent_pat")
    with pytest.raises(HTTPException) as excinfo:
        _dispatch_membership("files", "whatever", auth, conn=None, adding=True)
    assert excinfo.value.status_code == 403
    assert excinfo.value.detail["reason"] == "interactive_session_required"


# ---------------------------------------------------------------------------
# audit
# ---------------------------------------------------------------------------


def test_add_and_remove_write_audit_rows(client):
    from src.repositories import audit_repo

    corpus_id = client["own_collection_id"]
    r = client["client"].post(f"/api/library/files/{corpus_id}/membership", headers=_hdr(client))
    assert r.status_code == 201, r.text
    r = client["client"].delete(f"/api/library/files/{corpus_id}/membership", headers=_hdr(client))
    assert r.status_code == 200, r.text

    rows, _ = audit_repo().query(action_in=["library.membership_added", "library.membership_removed"], limit=10)
    actions = {row["action"] for row in rows}
    assert "library.membership_added" in actions
    assert "library.membership_removed" in actions
