"""Tests for /api/data-packages/{slug} + /api/memory/domains/{slug} (Task 6.6).

Covers RBAC (admin bypass, grant required for non-admin), 404 on unknown
slug, and telemetry emission (data_package.view / memory_domain.view).
"""

from __future__ import annotations

import json
import uuid

import pytest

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
    from src.repositories.user_groups import UserGroupsRepository
    from src.repositories.user_group_members import UserGroupMembersRepository

    conn = get_system_db()
    g = UserGroupsRepository(conn).create(name=name, description="", created_by="test")
    gid = g["id"] if isinstance(g, dict) else g
    UserGroupMembersRepository(conn).add_member("analyst1", gid, source="test")
    conn.close()
    return gid


def _create_package(slug: str = "view-pkg") -> str:
    from src.repositories.data_packages import DataPackagesRepository

    conn = get_system_db()
    pkg_id = DataPackagesRepository(conn).create(
        name="ViewPkg",
        slug=slug,
        description="d",
        icon="📦",
        color="#abc",
        created_by="test",
    )
    conn.close()
    return pkg_id


def _stack_surface_pat(user_id: str, email: str) -> str:
    import hashlib

    from app.auth.jwt import create_access_token
    from src.repositories import access_token_repo

    token_id = str(uuid.uuid4())
    jwt_token = create_access_token(user_id=user_id, email=email, token_id=token_id, typ="pat")
    access_token_repo().create(
        id=token_id,
        user_id=user_id,
        name="stack-surface-pat",
        token_hash=hashlib.sha256(jwt_token.encode()).hexdigest(),
        prefix=token_id.replace("-", "")[:8],
        surface="stack",
    )
    return jwt_token


def _set_draft(pkg_id: str) -> None:
    conn = get_system_db()
    conn.execute("UPDATE data_packages SET status = 'draft' WHERE id = ?", [pkg_id])
    conn.close()


def _create_domain(slug: str = "view-dom") -> str:
    from src.repositories.memory_domains import MemoryDomainsRepository

    conn = get_system_db()
    did = MemoryDomainsRepository(conn).create(
        name="ViewDom",
        slug=slug,
        description="d",
        icon="🎯",
        color="#dcfce7",
        created_by="test",
    )
    conn.close()
    return did


def _tag_items(domain_id: str, items: list[tuple[str, str, bool, str]]) -> None:
    """Create knowledge items and tag them into `domain_id`.

    Each tuple is `(id, title, is_personal, source_user)` — `is_personal`
    plus the contributor's e-mail is exactly what `_can_view_item` decides
    on."""
    from src.repositories import knowledge_repo, memory_domains_repo

    repo = knowledge_repo()
    for item_id, title, is_personal, source_user in items:
        repo.create(
            id=item_id,
            title=title,
            content="body",
            category="fixture",
            source_user=source_user,
            status="approved",
            is_personal=is_personal,
        )
        memory_domains_repo().add_item(domain_id, item_id, added_by="test")


def _telemetry_count(event_type: str, user_id: str, slug: str) -> int:
    conn = get_system_db()
    rows = conn.execute(
        "SELECT friction_tags FROM usage_events WHERE event_type = ? AND user_id = ? AND source = 'server'",
        [event_type, user_id],
    ).fetchall()
    conn.close()
    n = 0
    for r in rows:
        if r[0]:
            try:
                if json.loads(r[0]).get("slug") == slug:
                    n += 1
            except Exception:
                pass
    return n


class TestDataPackageView:
    def test_admin_can_view_any(self, seeded_app):
        _create_package("admin-view")
        resp = seeded_app["client"].get(
            "/api/data-packages/admin-view",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        assert resp.json()["slug"] == "admin-view"

    def test_non_admin_without_grant_403(self, seeded_app):
        _create_package("forbidden")
        resp = seeded_app["client"].get(
            "/api/data-packages/forbidden",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403

    def test_non_admin_with_grant_sees_detail_and_emits_view(self, seeded_app):
        gid = _create_group_with_analyst("ViewG")
        pkg_id = _create_package("granted-pkg")
        _grant(gid, "data_package", pkg_id)
        before = _telemetry_count("data_package.view", "analyst1", "granted-pkg")
        resp = seeded_app["client"].get(
            "/api/data-packages/granted-pkg?source=browse",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200
        after = _telemetry_count("data_package.view", "analyst1", "granted-pkg")
        assert after == before + 1

    def test_unknown_slug_404(self, seeded_app):
        resp = seeded_app["client"].get(
            "/api/data-packages/does-not-exist",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404


class TestDataPackageDetailView:
    def test_admin_can_view_any(self, seeded_app):
        _create_package("admin-detail")
        resp = seeded_app["client"].get(
            "/api/data-packages/admin-detail/detail",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["slug"] == "admin-detail"
        assert body["tables"] == []
        assert body["effective_requirement"] == "available"
        assert body["in_stack"] is False
        assert body["badges"] == ["new"]

    def test_non_admin_without_grant_403(self, seeded_app):
        _create_package("detail-forbidden")
        resp = seeded_app["client"].get(
            "/api/data-packages/detail-forbidden/detail",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403

    def test_non_admin_with_grant_sees_tables_and_emits_view(self, seeded_app):
        from src.db import get_system_db
        from src.repositories.data_packages import DataPackagesRepository
        from src.repositories.table_registry import TableRegistryRepository

        table_id = f"t-{uuid.uuid4().hex[:8]}"
        conn = get_system_db()
        TableRegistryRepository(conn).register(
            id=table_id,
            name="Detail Table",
            source_type="keboola",
            bucket="in.c-test",
            source_table=table_id,
            query_mode="local",
        )
        conn.close()

        gid = _create_group_with_analyst("DetailG")
        pkg_id = _create_package("detail-granted")
        DataPackagesRepository(get_system_db()).add_table(pkg_id, table_id, added_by="test")
        _grant(gid, "data_package", pkg_id)

        before = _telemetry_count("data_package.view", "analyst1", "detail-granted")
        resp = seeded_app["client"].get(
            "/api/data-packages/detail-granted/detail?source=browse",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert [t["name"] for t in body["tables"]] == ["Detail Table"]
        after = _telemetry_count("data_package.view", "analyst1", "detail-granted")
        assert after == before + 1

    def test_tables_carry_their_synced_row_count(self, seeded_app):
        from src.repositories.data_packages import DataPackagesRepository
        from src.repositories.sync_state import SyncStateRepository
        from src.repositories.table_registry import TableRegistryRepository

        synced = f"t-{uuid.uuid4().hex[:8]}"
        unsynced = f"t-{uuid.uuid4().hex[:8]}"
        conn = get_system_db()
        for table_id, name in ((synced, "Synced"), (unsynced, "Unsynced")):
            TableRegistryRepository(conn).register(
                id=table_id,
                name=name,
                source_type="keboola",
                bucket="in.c-test",
                source_table=table_id,
                query_mode="local",
            )
        SyncStateRepository(conn).update_sync(synced, rows=4820, file_size_bytes=1_800_000, hash="h")
        TableRegistryRepository(conn).update_docs(
            synced,
            platforms=["web", 7],
            gotchas=[{"key": True, "body": "ids repeat"}, {"key": True}, "not a gotcha"],
        )
        conn.close()
        pkg_id = _create_package("detail-rows")
        repo = DataPackagesRepository(get_system_db())
        repo.add_table(pkg_id, synced, added_by="test")
        repo.add_table(pkg_id, unsynced, added_by="test")

        resp = seeded_app["client"].get(
            "/api/data-packages/detail-rows/detail",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        rows = {t["name"]: t["rows"] for t in resp.json()["tables"]}
        assert rows == {"Synced": 4820, "Unsynced": None}
        synced_table = next(t for t in resp.json()["tables"] if t["name"] == "Synced")
        assert synced_table["gotchas"] == [{"key": True, "body": "ids repeat"}]
        assert synced_table["platforms"] == ["web", "7"]

    def test_unknown_slug_404(self, seeded_app):
        resp = seeded_app["client"].get(
            "/api/data-packages/does-not-exist/detail",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404

    def test_draft_package_is_404_not_403_for_non_admin(self, seeded_app):
        from src.db import get_system_db

        pkg_id = _create_package("draft-detail")
        conn = get_system_db()
        conn.execute("UPDATE data_packages SET status = 'draft' WHERE id = ?", [pkg_id])
        conn.close()
        resp = seeded_app["client"].get(
            "/api/data-packages/draft-detail/detail",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 404

    def test_admin_still_sees_a_draft_package(self, seeded_app):
        from src.db import get_system_db

        pkg_id = _create_package("draft-detail-admin")
        conn = get_system_db()
        conn.execute("UPDATE data_packages SET status = 'draft' WHERE id = ?", [pkg_id])
        conn.close()
        resp = seeded_app["client"].get(
            "/api/data-packages/draft-detail-admin/detail",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200

    @pytest.mark.parametrize(("status", "deliverable"), [("prod", True), ("coming-soon", False)])
    def test_deliverable_follows_the_package_status(self, seeded_app, status, deliverable):
        from src.repositories import data_packages_repo

        slug = f"deliverable-{uuid.uuid4().hex[:6]}"
        pkg_id = _create_package(slug)
        data_packages_repo().update(pkg_id, status=status)
        resp = seeded_app["client"].get(
            f"/api/data-packages/{slug}/detail",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["deliverable"] is deliverable

    @pytest.mark.parametrize(("auto", "expected_in_stack"), [(True, True), (False, False)])
    def test_in_stack_follows_the_stack_resolver(self, seeded_app, monkeypatch, auto, expected_in_stack):
        monkeypatch.setattr("app.instance_config.get_stack_auto_membership", lambda: auto)
        gid = _create_group_with_analyst(f"AutoG-{uuid.uuid4().hex[:6]}")
        slug = f"auto-{uuid.uuid4().hex[:6]}"
        pkg_id = _create_package(slug)
        _grant(gid, "data_package", pkg_id, requirement="available")
        resp = seeded_app["client"].get(
            f"/api/data-packages/{slug}/detail",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["in_stack"] is expected_in_stack
        assert body["materialized"] is False

    def test_granted_member_gets_404_for_a_draft_on_both_package_reads(self, seeded_app):
        gid = _create_group_with_analyst(f"DraftG-{uuid.uuid4().hex[:6]}")
        slug = f"draft-granted-{uuid.uuid4().hex[:6]}"
        pkg_id = _create_package(slug)
        _grant(gid, "data_package", pkg_id)
        _set_draft(pkg_id)
        client = seeded_app["client"]
        headers = _auth(seeded_app["analyst_token"])
        assert client.get(f"/api/data-packages/{slug}", headers=headers).status_code == 404
        assert client.get(f"/api/data-packages/{slug}/detail", headers=headers).status_code == 404

    def test_stack_scoped_admin_token_cannot_read_an_ungranted_package(self, seeded_app):
        slug = f"stack-admin-{uuid.uuid4().hex[:6]}"
        _create_package(slug)
        token = _stack_surface_pat("admin1", "admin@test.com")
        resp = seeded_app["client"].get(f"/api/data-packages/{slug}/detail", headers=_auth(token))
        assert resp.status_code == 403

    def test_stack_scoped_admin_token_gets_404_for_a_draft(self, seeded_app):
        slug = f"stack-admin-draft-{uuid.uuid4().hex[:6]}"
        _set_draft(_create_package(slug))
        token = _stack_surface_pat("admin1", "admin@test.com")
        resp = seeded_app["client"].get(f"/api/data-packages/{slug}/detail", headers=_auth(token))
        assert resp.status_code == 404


class TestMemoryDomainView:
    def test_admin_can_view_any(self, seeded_app):
        _create_domain("admin-dom")
        resp = seeded_app["client"].get(
            "/api/memory/domains/admin-dom",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        assert resp.json()["slug"] == "admin-dom"

    def test_non_admin_without_grant_403(self, seeded_app):
        _create_domain("priv-dom")
        resp = seeded_app["client"].get(
            "/api/memory/domains/priv-dom",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 403

    def test_non_admin_with_grant_sees_detail_and_emits_view(self, seeded_app):
        gid = _create_group_with_analyst("ViewDomG")
        did = _create_domain("granted-dom")
        _grant(gid, "memory_domain", did)
        before = _telemetry_count("memory_domain.view", "analyst1", "granted-dom")
        resp = seeded_app["client"].get(
            "/api/memory/domains/granted-dom?source=my-stack",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200
        after = _telemetry_count("memory_domain.view", "analyst1", "granted-dom")
        assert after == before + 1

    def test_unknown_slug_404(self, seeded_app):
        resp = seeded_app["client"].get(
            "/api/memory/domains/nope",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 404

    def test_a_domain_member_does_not_see_someone_elses_personal_item(self, seeded_app):
        """Devin #2529 round 9 (security): reaching a domain is a
        DOMAIN-level grant, but a personal knowledge item inside it belongs
        to its contributor. The detail payload used to return every tagged
        item to anyone who could see the domain — the same per-item rule
        `/api/memory`'s browse applies (`_can_view_item`) must apply here."""
        gid = _create_group_with_analyst("PersonalItemG")
        did = _create_domain("personal-dom")
        _grant(gid, "memory_domain", did)
        _tag_items(
            did,
            [
                ("shared-item", "Shared note", False, "someone@else.com"),
                ("private-item", "Private note", True, "someone@else.com"),
                ("own-private-item", "My private note", True, "analyst@test.com"),
            ],
        )

        resp = seeded_app["client"].get(
            "/api/memory/domains/personal-dom",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        ids = {i["id"] for i in resp.json()["items"]}
        assert "shared-item" in ids
        assert "own-private-item" in ids, "a contributor keeps their own personal item"
        assert "private-item" not in ids, "another contributor's personal item must not leak"

    def test_the_library_detail_route_applies_the_same_item_filter(self, seeded_app):
        """The second reader of the same payload — the new Library detail
        route — must not be a way around it."""
        gid = _create_group_with_analyst("PersonalItemLibG")
        did = _create_domain("personal-lib-dom")
        _grant(gid, "memory_domain", did, requirement="required")
        _tag_items(
            did,
            [
                ("lib-shared-item", "Shared note", False, "someone@else.com"),
                ("lib-private-item", "Private note", True, "someone@else.com"),
            ],
        )

        resp = seeded_app["client"].get(
            f"/api/library/memory_domain/{did}",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert resp.status_code == 200, resp.text
        ids = {i["id"] for i in resp.json()["detail"]["items"]}
        assert "lib-shared-item" in ids
        assert "lib-private-item" not in ids

    def test_an_admin_still_sees_every_item(self, seeded_app):
        """`_is_privileged_viewer` is the documented exception — the same one
        `/api/memory` browse honours."""
        did = _create_domain("admin-personal-dom")
        _tag_items(did, [("admin-private-item", "Private note", True, "someone@else.com")])
        resp = seeded_app["client"].get(
            "/api/memory/domains/admin-personal-dom",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert resp.status_code == 200
        assert "admin-private-item" in {i["id"] for i in resp.json()["items"]}
