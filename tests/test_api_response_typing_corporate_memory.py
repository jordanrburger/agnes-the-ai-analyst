from __future__ import annotations

import uuid

from app.api.memory import DismissResponse, MemoryStatsResponse, VoteCountsResponse
from app.api.memory_domain_suggestions import SuggestionCreatedResponse
from app.api.stack import StackItemsResponse, SubscribeResponse
from app.api.stack_views import MemoryDomainDetailResponse, MemoryOverviewResponse
from src.db import get_system_db


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _grant(group_id: str, resource_type: str, resource_id: str, requirement: str = "available") -> None:
    conn = get_system_db()
    conn.execute(
        "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
        "requirement, assigned_at, assigned_by) "
        "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP, 'test')",
        [str(uuid.uuid4()), group_id, resource_type, resource_id, requirement],
    )
    conn.close()


def _create_group_with_analyst(name: str) -> str:
    from src.repositories.user_group_members import UserGroupMembersRepository
    from src.repositories.user_groups import UserGroupsRepository

    conn = get_system_db()
    g = UserGroupsRepository(conn).create(name=name, description="", created_by="test")
    gid = g["id"] if isinstance(g, dict) else g
    UserGroupMembersRepository(conn).add_member("analyst1", gid, source="test")
    conn.close()
    return gid


def _create_domain(slug: str, name: str = "TypingDom") -> str:
    from src.repositories.memory_domains import MemoryDomainsRepository

    conn = get_system_db()
    did = MemoryDomainsRepository(conn).create(
        name=name, slug=slug, description="d", icon="🎯", color="#dcfce7", created_by="test"
    )
    conn.close()
    return did


def _create_item(
    item_id: str,
    source_user: str = "analyst@test.com",
    *,
    title: str = "Typing item",
    is_required: bool = False,
    is_personal: bool = False,
) -> None:
    from src.repositories import knowledge_repo

    knowledge_repo().create(
        id=item_id,
        title=title,
        content="body",
        category="fixture",
        source_user=source_user,
        status="approved",
        is_required=is_required,
        is_personal=is_personal,
    )


def _set_created_at(item_id: str, created_at: str) -> None:
    conn = get_system_db()
    conn.execute("UPDATE knowledge_items SET created_at = ? WHERE id = ?", [created_at, item_id])
    conn.close()


class TestStackTyping:
    def test_list_stack_shape_matches_model(self, seeded_app):
        gid = _create_group_with_analyst("TypeStackG")
        did = _create_domain("type-stack-dom")
        _grant(gid, "memory_domain", did)
        resp = seeded_app["client"].get("/api/stack?type=memory_domain", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {"items"}
        row = next(i for i in body["items"] if i["id"] == did)
        assert set(row.keys()) == {
            "id",
            "name",
            "description",
            "icon",
            "color",
            "requirement",
            "in_stack",
            "materialized",
        }
        validated = StackItemsResponse.model_validate(body)
        assert validated.model_dump(mode="json") == body

    def test_browse_stack_shape_matches_model(self, seeded_app):
        gid = _create_group_with_analyst("TypeBrowseG")
        did = _create_domain("type-browse-dom")
        _grant(gid, "memory_domain", did)
        resp = seeded_app["client"].get(
            "/api/stack/browse?type=memory_domain", headers=_auth(seeded_app["analyst_token"])
        )
        assert resp.status_code == 200
        body = resp.json()
        validated = StackItemsResponse.model_validate(body)
        assert validated.model_dump(mode="json") == body

    def test_subscribe_response_shape(self, seeded_app):
        gid = _create_group_with_analyst("TypeSubG")
        did = _create_domain("type-sub-dom")
        _grant(gid, "memory_domain", did)
        resp = seeded_app["client"].post(
            "/api/stack/subscribe",
            json={"resource_type": "memory_domain", "resource_id": did},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body == {"subscribed": True}
        assert SubscribeResponse.model_validate(body).model_dump(mode="json") == body


class TestMemoryDomainDetailTyping:
    def test_shape_matches_model(self, seeded_app):
        did = _create_domain("type-detail-dom")
        item_id = "type-detail-item"
        _create_item(item_id)
        from src.repositories import memory_domains_repo

        memory_domains_repo().add_item(did, item_id, added_by="test")
        resp = seeded_app["client"].get("/api/memory/domains/type-detail-dom", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {
            "id",
            "slug",
            "name",
            "description",
            "icon",
            "color",
            "requirement",
            "in_stack",
            "in_stack_is_local",
            "required_count",
            "items",
        }
        row = body["items"][0]
        assert set(row.keys()) == {
            "id",
            "title",
            "content",
            "status",
            "is_required",
            "category",
            "source_type",
            "confidence",
            "tags",
            "upvotes",
            "downvotes",
            "dismissed_by_me",
            "contributors",
            "follow_ups",
        }
        assert row["upvotes"] == 0
        assert row["downvotes"] == 0
        assert row["contributors"] == [{"name": "analyst", "initials": "AN"}]
        validated = MemoryDomainDetailResponse.model_validate(body)
        assert validated.model_dump(mode="json") == body

    def test_required_count_and_in_stack_reflect_the_domain(self, seeded_app):
        from src.repositories import knowledge_repo, memory_domains_repo

        did = _create_domain("type-detail-required-dom")
        gid = _create_group_with_analyst("TypeDetailRequiredG")
        _grant(gid, "memory_domain", did, requirement="required")
        item_id = "type-detail-required-item"
        knowledge_repo().create(
            id=item_id,
            title="Typing item",
            content="body",
            category="fixture",
            source_user="analyst@test.com",
            status="approved",
            is_required=True,
        )
        memory_domains_repo().add_item(did, item_id, added_by="test")
        resp = seeded_app["client"].get(
            "/api/memory/domains/type-detail-required-dom", headers=_auth(seeded_app["analyst_token"])
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["required_count"] == 1
        assert body["requirement"] == "required"
        assert body["in_stack"] is True

    def test_items_are_required_first_then_newest_first(self, seeded_app):
        from src.repositories import memory_domains_repo

        did = _create_domain("type-detail-order-dom")
        _create_item("order-a-old", title="A old")
        _create_item("order-b-new", title="B new")
        _create_item("order-z-required", title="Z required", is_required=True)
        _set_created_at("order-a-old", "2026-01-01 00:00:00")
        _set_created_at("order-b-new", "2026-03-01 00:00:00")
        _set_created_at("order-z-required", "2026-02-01 00:00:00")
        for item_id in ("order-a-old", "order-b-new", "order-z-required"):
            memory_domains_repo().add_item(did, item_id, added_by="test")
        resp = seeded_app["client"].get(
            "/api/memory/domains/type-detail-order-dom", headers=_auth(seeded_app["admin_token"])
        )
        assert resp.status_code == 200
        assert [i["id"] for i in resp.json()["items"]] == ["order-z-required", "order-b-new", "order-a-old"]


class TestMemoryStatsTyping:
    def test_shape_matches_model(self, seeded_app):
        resp = seeded_app["client"].get("/api/memory/stats", headers=_auth(seeded_app["admin_token"]))
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {
            "total",
            "by_status",
            "categories",
            "by_domain",
            "by_source_type",
            "by_tag",
            "by_audience",
        }
        validated = MemoryStatsResponse.model_validate(body)
        assert validated.model_dump(mode="json") == body


class TestVoteAndDismissTyping:
    def test_vote_response_shape(self, seeded_app):
        item_id = "type-vote-item"
        _create_item(item_id)
        resp = seeded_app["client"].post(
            f"/api/memory/{item_id}/vote",
            json={"vote": 1},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {"upvotes", "downvotes"}
        assert VoteCountsResponse.model_validate(body).model_dump(mode="json") == body

    def test_dismiss_response_shape(self, seeded_app):
        item_id = "type-dismiss-item"
        _create_item(item_id)
        resp = seeded_app["client"].post(
            f"/api/memory/{item_id}/dismiss",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body == {"id": item_id, "dismissed": True}
        assert DismissResponse.model_validate(body).model_dump(mode="json") == body


class TestMemoryOverviewTyping:
    def test_shape_matches_model(self, seeded_app):
        gid = _create_group_with_analyst("TypeOverviewG")
        did = _create_domain("type-overview-dom")
        _grant(gid, "memory_domain", did)
        item_id = "type-overview-item"
        _create_item(item_id)
        from src.repositories import memory_domains_repo

        memory_domains_repo().add_item(did, item_id, added_by="test")
        resp = seeded_app["client"].get("/api/memory/overview", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {"entries", "stack_entries", "pending_review_count"}
        row = next(e for e in body["stack_entries"] if e["id"] == did)
        assert set(row.keys()) == {
            "id",
            "slug",
            "name",
            "description",
            "icon",
            "color",
            "status",
            "requirement",
            "in_stack",
            "in_stack_is_local",
            "items_count",
            "required_count",
        }
        assert row["slug"] == "type-overview-dom"
        assert row["items_count"] == 1
        validated = MemoryOverviewResponse.model_validate(body)
        assert validated.model_dump(mode="json") == body

    def test_counts_exclude_other_contributors_personal_items(self, seeded_app):
        from src.repositories import memory_domains_repo

        from src.repositories.user_group_members import UserGroupMembersRepository

        gid = _create_group_with_analyst("TypeOverviewPersonalG")
        conn = get_system_db()
        UserGroupMembersRepository(conn).add_member("admin1", gid, source="test")
        conn.close()
        did = _create_domain("type-overview-personal-dom")
        _grant(gid, "memory_domain", did)
        _create_item("personal-shared", title="Shared")
        _create_item("personal-mine", title="Mine", is_personal=True)
        _create_item("personal-theirs", "other@test.com", title="Theirs", is_required=True, is_personal=True)
        for item_id in ("personal-shared", "personal-mine", "personal-theirs"):
            memory_domains_repo().add_item(did, item_id, added_by="test")

        analyst = seeded_app["client"].get("/api/memory/overview", headers=_auth(seeded_app["analyst_token"]))
        row = next(e for e in analyst.json()["stack_entries"] if e["id"] == did)
        assert (row["items_count"], row["required_count"]) == (2, 0)

        admin = seeded_app["client"].get("/api/memory/overview", headers=_auth(seeded_app["admin_token"]))
        admin_rows = admin.json()["entries"] + admin.json()["stack_entries"]
        admin_row = next(e for e in admin_rows if e["id"] == did)
        assert (admin_row["items_count"], admin_row["required_count"]) == (3, 1)

    def test_legacy_page_agrees_with_overview_on_personal_only_domain(self, seeded_app, monkeypatch):
        import app.web.router as web_router
        from src.repositories import memory_domains_repo

        monkeypatch.setattr(web_router, "get_named_browse_destinations_enabled", lambda: False)
        monkeypatch.setattr(web_router, "get_ui_layout", lambda: "topnav")

        gid = _create_group_with_analyst("TypeOverviewLegacyG")
        shown = _create_domain("type-legacy-shown-dom", name="LegacyShownDomain")
        hidden = _create_domain("type-legacy-hidden-dom", name="LegacyHiddenDomain")
        _grant(gid, "memory_domain", shown)
        _grant(gid, "memory_domain", hidden)
        _create_item("legacy-shared", title="Shared")
        _create_item("legacy-theirs", "other@test.com", title="Theirs", is_personal=True)
        memory_domains_repo().add_item(shown, "legacy-shared", added_by="test")
        memory_domains_repo().add_item(hidden, "legacy-theirs", added_by="test")
        headers = _auth(seeded_app["analyst_token"])

        overview = seeded_app["client"].get("/api/memory/overview", headers=headers).json()
        overview_ids = {e["id"] for e in overview["entries"] + overview["stack_entries"]}
        assert shown in overview_ids
        assert hidden not in overview_ids

        page = seeded_app["client"].get("/corporate-memory", headers=headers, follow_redirects=False)
        assert page.status_code == 200
        assert "LegacyShownDomain" in page.text
        assert "LegacyHiddenDomain" not in page.text


class TestMemoryDomainSuggestionTyping:
    def test_suggest_response_shape(self, seeded_app):
        resp = seeded_app["client"].post(
            "/api/memory-domain-suggestions",
            json={"name": "New domain", "description": "d", "rationale": "r"},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 201
        body = resp.json()
        assert set(body.keys()) == {"id"}
        assert SuggestionCreatedResponse.model_validate(body).model_dump(mode="json") == body
