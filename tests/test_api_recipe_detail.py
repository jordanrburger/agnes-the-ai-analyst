from __future__ import annotations

import uuid

from src.db import get_system_db


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _create_table(name: str) -> str:
    from src.repositories import table_registry_repo

    conn = get_system_db()
    repo = table_registry_repo()
    tid = str(uuid.uuid4())
    repo.register(
        id=tid,
        name=name,
        source_type="local",
        query_mode="local",
    )
    conn.close()
    return tid


def _create_recipe(slug: str, title: str, status: str = "prod", related_table_ids=None) -> str:
    from src.repositories.recipes import RecipesRepository

    conn = get_system_db()
    rid = RecipesRepository(conn).create(
        slug=slug,
        title=title,
        description="A recipe.",
        icon=None,
        color="#336699",
        sql_template="SELECT 1",
        related_table_ids=related_table_ids,
        status=status,
        created_by="test",
    )
    conn.close()
    return rid


def _group_with(user_id: str, name: str) -> str:
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    g = UserGroupsRepository(conn).create(name=name, description="", created_by="test")
    gid = g["id"] if isinstance(g, dict) else g
    UserGroupMembersRepository(conn).add_member(user_id, gid, source="test")
    conn.close()
    return gid


def _grant(group_id: str, recipe_id: str, requirement: str = "available") -> None:
    conn = get_system_db()
    conn.execute(
        "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
        "requirement, assigned_at, assigned_by) "
        "VALUES (?, ?, 'recipe', ?, ?, CURRENT_TIMESTAMP, 'test')",
        [str(uuid.uuid4()), group_id, recipe_id, requirement],
    )
    conn.close()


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
