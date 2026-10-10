from __future__ import annotations

import uuid

from app.auth import elevation
from app.auth.dependencies import get_current_user
from app.auth.session_principal import AgentPrincipal
from src.repositories import (
    recipes_repo,
    resource_grants_repo,
    table_registry_repo,
    user_group_members_repo,
    user_groups_repo,
)


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _create_table(name: str) -> str:
    tid = str(uuid.uuid4())
    table_registry_repo().register(
        id=tid,
        name=name,
        source_type="local",
        query_mode="local",
    )
    return tid


def _create_recipe(slug: str, title: str, status: str = "prod", related_table_ids=None, created_by: str = "test") -> str:
    return recipes_repo().create(
        slug=slug,
        title=title,
        description="A recipe.",
        icon=None,
        color="#336699",
        sql_template="SELECT 1",
        related_table_ids=related_table_ids,
        status=status,
        created_by=created_by,
    )


def _group_with(user_id: str, name: str) -> str:
    g = user_groups_repo().create(name=name, description="", created_by="test")
    gid = g["id"] if isinstance(g, dict) else g
    user_group_members_repo().add_member(user_id, gid, source="test")
    return gid


def _grant(group_id: str, recipe_id: str, requirement: str = "available") -> None:
    resource_grants_repo().create(
        group_id=group_id,
        resource_type="recipe",
        resource_id=recipe_id,
        assigned_by="test",
        requirement=requirement,
    )


def _as_agent(seeded_app, recipe_ids):
    principal = AgentPrincipal(
        session_id="agent-sess-recipe",
        agent_id="agent-recipe",
        owner_user_id="admin1",
        owner_email="admin@test.com",
        intersection={"recipe": frozenset(recipe_ids)},
    )
    seeded_app["client"].app.dependency_overrides[get_current_user] = lambda: principal


class TestRecipeDetailRead:
    def test_admin_gets_full_detail_with_resolved_related_tables(self, seeded_app):
        tid = _create_table("orders")
        _create_recipe("r-detail-1", "Detail One", related_table_ids=[tid])
        resp = seeded_app["client"].get(
            "/api/recipes/r-detail-1/detail",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["slug"] == "r-detail-1"
        assert body["title"] == "Detail One"
        assert body["sql_template"] == "SELECT 1"
        assert body["related_tables"] == [{"id": tid, "name": "orders"}]

    def test_detail_names_the_owner_and_when_it_last_changed(self, seeded_app):
        from src.repositories import users_repo

        users_repo().create(id="owner-1", email="jane.doe@example.com", name="Jane Doe")
        _create_recipe("r-owned", "Owned", created_by="Jane.Doe@example.com")
        _create_recipe("r-unknown-email", "Unknown email", created_by="ghost@example.com")
        _create_recipe("r-opaque", "Opaque id", created_by="svc-123")
        get = lambda slug: seeded_app["client"].get(
            f"/api/recipes/{slug}/detail", headers=_auth(seeded_app["admin_token"])
        ).json()
        owned = get("r-owned")
        assert owned["owner"] == "Jane Doe"
        assert owned["updated_at"].endswith("+00:00")
        assert get("r-unknown-email")["owner"] == "ghost@example.com"
        assert get("r-opaque")["owner"] is None

    def test_missing_slug_is_404(self, seeded_app):
        resp = seeded_app["client"].get(
            "/api/recipes/does-not-exist/detail",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404

    def test_dropped_related_table_id_is_skipped_not_errored(self, seeded_app):
        _create_recipe("r-detail-2", "Detail Two", related_table_ids=["no-such-table"])
        resp = seeded_app["client"].get(
            "/api/recipes/r-detail-2/detail",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        assert resp.json()["related_tables"] == []

    def test_analyst_without_grant_gets_404(self, seeded_app):
        _create_recipe("r-detail-hidden", "Hidden")
        resp = seeded_app["client"].get(
            "/api/recipes/r-detail-hidden/detail",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 404

    def test_analyst_with_grant_gets_detail(self, seeded_app):
        rid = _create_recipe("r-detail-visible", "Visible")
        gid = _group_with("analyst1", "Analysts-recipe-detail")
        _grant(gid, rid, "available")
        resp = seeded_app["client"].get(
            "/api/recipes/r-detail-visible/detail",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200
        assert resp.json()["slug"] == "r-detail-visible"

    def test_draft_recipe_is_404_for_non_admin_even_with_grant(self, seeded_app):
        rid = _create_recipe("r-detail-draft", "Draft", status="draft")
        gid = _group_with("analyst1", "Analysts-recipe-draft")
        _grant(gid, rid, "available")
        resp = seeded_app["client"].get(
            "/api/recipes/r-detail-draft/detail",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 404

    def test_agent_principal_reads_recipe_in_scope(self, seeded_app):
        rid = _create_recipe("r-detail-agent-in", "Agent In")
        _as_agent(seeded_app, [rid])
        try:
            resp = seeded_app["client"].get("/api/recipes/r-detail-agent-in/detail")
        finally:
            seeded_app["client"].app.dependency_overrides.pop(get_current_user, None)
        assert resp.status_code == 200
        assert resp.json()["slug"] == "r-detail-agent-in"

    def test_agent_principal_out_of_scope_is_404_even_for_admin_owner(self, seeded_app):
        _create_recipe("r-detail-agent-out", "Agent Out")
        _as_agent(seeded_app, [])
        try:
            resp = seeded_app["client"].get("/api/recipes/r-detail-agent-out/detail")
        finally:
            seeded_app["client"].app.dependency_overrides.pop(get_current_user, None)
        assert resp.status_code == 404

    def test_paused_admin_without_grant_gets_404(self, seeded_app):
        _create_recipe("r-detail-paused-hidden", "Paused Hidden")
        client = seeded_app["client"]
        client.cookies.set(elevation.ELEVATION_COOKIE, elevation.PAUSED)
        try:
            resp = client.get(
                "/api/recipes/r-detail-paused-hidden/detail",
                headers=_auth(seeded_app["admin_token"]),
            )
        finally:
            client.cookies.clear()
        assert resp.status_code == 404

    def test_paused_admin_sees_granted_prod_recipe_but_not_draft(self, seeded_app):
        rid = _create_recipe("r-detail-paused-granted", "Paused Granted")
        did = _create_recipe("r-detail-paused-draft", "Paused Draft", status="draft")
        gid = _group_with("admin1", "Admins-recipe-paused")
        _grant(gid, rid, "available")
        _grant(gid, did, "available")
        client = seeded_app["client"]
        client.cookies.set(elevation.ELEVATION_COOKIE, elevation.PAUSED)
        try:
            granted = client.get(
                "/api/recipes/r-detail-paused-granted/detail",
                headers=_auth(seeded_app["admin_token"]),
            )
            draft = client.get(
                "/api/recipes/r-detail-paused-draft/detail",
                headers=_auth(seeded_app["admin_token"]),
            )
        finally:
            client.cookies.clear()
        assert granted.status_code == 200
        assert draft.status_code == 404

    def test_paused_admin_list_matches_detail_visibility(self, seeded_app):
        rid = _create_recipe("r-list-paused-granted", "List Paused Granted")
        _create_recipe("r-list-paused-hidden", "List Paused Hidden")
        did = _create_recipe("r-list-paused-draft", "List Paused Draft", status="draft")
        gid = _group_with("admin1", "Admins-recipe-list-paused")
        _grant(gid, rid, "available")
        _grant(gid, did, "available")
        client = seeded_app["client"]
        client.cookies.set(elevation.ELEVATION_COOKIE, elevation.PAUSED)
        try:
            resp = client.get("/api/recipes", headers=_auth(seeded_app["admin_token"]))
        finally:
            client.cookies.clear()
        assert resp.status_code == 200
        slugs = {item["slug"] for item in resp.json()["items"]}
        assert "r-list-paused-granted" in slugs
        assert "r-list-paused-hidden" not in slugs
        assert "r-list-paused-draft" not in slugs
