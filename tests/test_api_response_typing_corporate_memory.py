"""Pinning tests for issue #3132's corporate-memory typing pass.

Each of these routes gained a ``response_model`` with NO wire-shape change —
these tests assert the exact key set a representative response carries is
unchanged from before typing, and that the new Pydantic model round-trips
that same shape losslessly.
"""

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


def _create_domain(slug: str) -> str:
    from src.repositories.memory_domains import MemoryDomainsRepository

    conn = get_system_db()
    did = MemoryDomainsRepository(conn).create(
        name="TypingDom", slug=slug, description="d", icon="🎯", color="#dcfce7", created_by="test"
    )
    conn.close()
    return did


def _create_item(item_id: str, source_user: str = "analyst@test.com") -> None:
    from src.repositories import knowledge_repo

    knowledge_repo().create(
        id=item_id,
        title="Typing item",
        content="body",
        category="fixture",
        source_user=source_user,
        status="approved",
    )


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
