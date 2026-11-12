from __future__ import annotations

import uuid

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
        _create_domain("type-detail-dom")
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
            "items",
        }
        validated = MemoryDomainDetailResponse.model_validate(body)
        assert validated.model_dump(mode="json") == body

    def test_requirement_and_in_stack_reflect_the_domain(self, seeded_app):
        did = _create_domain("type-detail-required-dom")
        gid = _create_group_with_analyst("TypeDetailRequiredG")
        _grant(gid, "memory_domain", did, requirement="required")
        resp = seeded_app["client"].get(
            "/api/memory/domains/type-detail-required-dom", headers=_auth(seeded_app["analyst_token"])
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["requirement"] == "required"
        assert body["in_stack"] is True


class TestMemoryOverviewTyping:
    def test_shape_matches_model(self, seeded_app):
        gid = _create_group_with_analyst("TypeOverviewG")
        did = _create_domain("type-overview-dom")
        _grant(gid, "memory_domain", did, requirement="required")
        resp = seeded_app["client"].get("/api/memory/overview", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        body = resp.json()
        assert set(body.keys()) == {"entries", "stack_entries"}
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
        }
        assert row["slug"] == "type-overview-dom"
        assert row["items_count"] == 0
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
