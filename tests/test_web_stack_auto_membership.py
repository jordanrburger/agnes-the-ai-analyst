"""API coverage for the auto-membership stack model.

Every RBAC-granted data package / memory domain is automatically in the
caller's stack. The standalone My Stack page (which used to render this as a
locked *Required* group vs. an overflow-removable *Added by you* group) is
retired — folded into the Library (#1088; /stack now 302s to
/library?stack=in_stack). The Library's OWN auto-membership rendering is not
a byte-for-byte port of My Stack's: droppability is keyed purely on
membership mode there (auto-membership never offers Remove, for ANY tier —
see ``tests/test_web_library.py::test_library_available_grant_reads_in_stack_and_offers_no_toggle``),
where My Stack additionally offered Remove for non-required grants. That
Library behavior is the current product truth and is covered in
``tests/test_web_library.py``; nothing from this module's retired
``TestAddedByYouGroup`` was carried forward, since re-asserting My Stack's
wording against Library would just pin a UI that no longer exists.

What remains here is genuinely API-level and orthogonal to which page (if
any) renders it — the subscribe/unsubscribe API is unchanged.
"""

from __future__ import annotations

import uuid

import pytest


@pytest.fixture(autouse=True)
def _auto_membership_mode(monkeypatch):
    """This suite pins the AUTO-membership semantics, which are opt-in since
    the classic subscribe model became the default again (spec
    2026-08-07-default-chrome-ux-parity). Classic-mode contracts live in
    tests/test_stack_membership_modes.py."""
    monkeypatch.setenv("AGNES_STACK_AUTO_MEMBERSHIP", "1")


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _grant_available_package(conn, *, slug: str, name: str, user_id: str) -> str:
    from src.repositories.data_packages import DataPackagesRepository
    from src.repositories.user_group_members import UserGroupMembersRepository

    pkg_id = DataPackagesRepository(conn).create(
        name=name,
        slug=slug,
        description="d",
        icon=None,
        color=None,
        created_by="test",
    )
    gid = conn.execute("SELECT id FROM user_groups WHERE name = 'Everyone'").fetchone()[0]
    UserGroupMembersRepository(conn).add_member(user_id, gid, source="test")
    conn.execute(
        "INSERT INTO resource_grants(id, group_id, resource_type, resource_id, "
        "requirement, assigned_at, assigned_by) "
        "VALUES (?, ?, 'data_package', ?, 'available', CURRENT_TIMESTAMP, 'test')",
        [str(uuid.uuid4()), gid, pkg_id],
    )
    return pkg_id


def _grant_package(slug: str, *, requirement: str, status: str = "prod", members=("analyst1",)) -> str:
    from src.repositories import data_packages_repo, resource_grants_repo, user_group_members_repo, user_groups_repo

    pkg_id = data_packages_repo().create(
        name=slug, slug=slug, description="d", icon=None, color=None, created_by="test", status=status
    )
    gid = user_groups_repo().get_by_name("Everyone")["id"]
    for member in members:
        user_group_members_repo().add_member(member, gid, source="test")
    resource_grants_repo().create(gid, "data_package", pkg_id, assigned_by="test", requirement=requirement)
    return pkg_id


class TestApiStackMaterializedField:
    def test_stack_endpoint_exposes_materialized(self, seeded_app):
        from src.db import get_system_db

        conn = get_system_db()
        pkg_id = _grant_available_package(
            conn, slug="materialized-field-pkg", name="Materialized Field Pkg", user_id="analyst1"
        )
        conn.close()

        c = seeded_app["client"]
        r = c.get("/api/stack?type=data_package", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200
        items = r.json()["items"]
        match = next(it for it in items if it["id"] == pkg_id)
        assert match["in_stack"] is True
        assert match["materialized"] is False

        r = c.post(
            "/api/stack/subscribe",
            json={"resource_type": "data_package", "resource_id": pkg_id},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert r.status_code == 200, r.text

        r = c.get("/api/stack?type=data_package", headers=_auth(seeded_app["analyst_token"]))
        items = r.json()["items"]
        match = next(it for it in items if it["id"] == pkg_id)
        assert match["materialized"] is True


class TestSubscribeResolvesReference:
    def _setup(self, slug):
        return _grant_package(slug, requirement="available")

    def _stored_ids(self, seeded_app, token):
        r = seeded_app["client"].get("/api/stack?type=data_package", headers=_auth(token))
        return {it["id"]: it for it in r.json()["items"]}

    def test_subscribe_by_slug_stores_package_id(self, seeded_app):
        pkg_id = self._setup("slug-resolve-pkg")
        token = seeded_app["analyst_token"]
        r = seeded_app["client"].post(
            "/api/stack/subscribe",
            json={"resource_type": "data_package", "resource_id": "slug-resolve-pkg"},
            headers=_auth(token),
        )
        assert r.status_code == 200, r.text
        items = self._stored_ids(seeded_app, token)
        assert items[pkg_id]["materialized"] is True
        assert "slug-resolve-pkg" not in items

    def test_unknown_reference_is_404_for_admin(self, seeded_app):
        r = seeded_app["client"].post(
            "/api/stack/subscribe",
            json={"resource_type": "data_package", "resource_id": "no-such-package"},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 404
        assert r.json()["detail"] == "no_such_resource"

    def test_non_admin_unknown_and_ungranted_answer_alike(self, seeded_app):
        from src.repositories import data_packages_repo

        data_packages_repo().create(
            name="Hidden", slug="hidden-pkg", description="d", icon=None, color=None, created_by="t"
        )
        token = seeded_app["analyst_token"]
        answers = []
        for ref in ("no-such-package", "hidden-pkg"):
            r = seeded_app["client"].post(
                "/api/stack/subscribe",
                json={"resource_type": "data_package", "resource_id": ref},
                headers=_auth(token),
            )
            answers.append((r.status_code, r.json()["detail"]))
        assert answers[0] == answers[1] == (403, "no_grant")

    def test_unknown_reference_unsubscribe_is_404_for_admin(self, seeded_app):
        r = seeded_app["client"].delete(
            "/api/stack/subscription/data_package/no-such-package",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 404
        assert r.json()["detail"] == "no_such_resource"

    def test_slug_equal_to_other_package_id_is_ambiguous(self, seeded_app):
        from src.repositories import data_packages_repo

        repo = data_packages_repo()
        a_id = repo.create(name="A", slug="amb-a", description="d", icon=None, color=None, created_by="t")
        repo.create(name="B", slug=a_id, description="d", icon=None, color=None, created_by="t")
        r = seeded_app["client"].post(
            "/api/stack/subscribe",
            json={"resource_type": "data_package", "resource_id": a_id},
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 409
        assert r.json()["detail"] == "ambiguous_resource_reference"

    def test_non_admin_collision_with_a_hidden_slug_owner_resolves_the_visible_one(self, seeded_app):
        from src.repositories import data_packages_repo

        a_id = _grant_package("amb-visible", requirement="available")
        data_packages_repo().create(
            name="B", slug=a_id, description="d", icon=None, color=None, created_by="t", status="draft"
        )
        r = seeded_app["client"].post(
            "/api/stack/subscribe",
            json={"resource_type": "data_package", "resource_id": a_id},
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert r.status_code == 200, r.text

    def test_unsubscribe_by_slug(self, seeded_app):
        pkg_id = self._setup("slug-unsub-pkg")
        token = seeded_app["analyst_token"]
        c = seeded_app["client"]
        c.post(
            "/api/stack/subscribe",
            json={"resource_type": "data_package", "resource_id": pkg_id},
            headers=_auth(token),
        )
        assert self._stored_ids(seeded_app, token)[pkg_id]["materialized"] is True
        r = c.delete("/api/stack/subscription/data_package/slug-unsub-pkg", headers=_auth(token))
        assert r.status_code == 204, r.text
        assert self._stored_ids(seeded_app, token)[pkg_id]["materialized"] is False


class TestHiddenRequiredResourceIsNotDisclosed:
    def _hidden_required(self):
        from app.services.stack_resolver import HIDDEN_STATUSES

        return _grant_package(
            "hidden-required-pkg",
            requirement="required",
            status=min(HIDDEN_STATUSES),
            members=("analyst1", "admin1"),
        )

    def _answer(self, r):
        return (r.status_code, r.content)

    def test_non_admin_delete_matches_unknown(self, seeded_app):
        self._hidden_required()
        c = seeded_app["client"]
        h = _auth(seeded_app["analyst_token"])
        hidden = c.delete("/api/stack/subscription/data_package/hidden-required-pkg", headers=h)
        unknown = c.delete("/api/stack/subscription/data_package/no-such-package", headers=h)
        assert self._answer(hidden) == self._answer(unknown)
        assert hidden.status_code == 204

    def test_non_admin_subscribe_matches_unknown(self, seeded_app):
        self._hidden_required()
        c = seeded_app["client"]
        h = _auth(seeded_app["analyst_token"])
        answers = []
        for ref in ("hidden-required-pkg", "no-such-package"):
            r = c.post(
                "/api/stack/subscribe",
                json={"resource_type": "data_package", "resource_id": ref},
                headers=h,
            )
            answers.append((r.status_code, r.json()["detail"]))
        assert answers[0] == answers[1] == (403, "no_grant")

    def test_subscription_to_a_package_hidden_later_is_still_dropped(self, seeded_app):
        from src.repositories import data_packages_repo, user_stack_subscriptions_repo

        pkg_id = _grant_package("hidden-later-pkg", requirement="available")
        c = seeded_app["client"]
        h = _auth(seeded_app["analyst_token"])
        r = c.post("/api/stack/subscribe", json={"resource_type": "data_package", "resource_id": pkg_id}, headers=h)
        assert r.status_code == 200, r.text
        data_packages_repo().update(pkg_id, status="draft")
        r = c.delete("/api/stack/subscription/data_package/hidden-later-pkg", headers=h)
        assert r.status_code == 204
        assert pkg_id not in user_stack_subscriptions_repo().list_for_user("analyst1", "data_package")

    def test_ambiguous_reference_to_two_hidden_packages_drops_nothing(self, seeded_app):
        from src.repositories import data_packages_repo, user_stack_subscriptions_repo

        c = seeded_app["client"]
        h = _auth(seeded_app["analyst_token"])
        a_id = _grant_package("amb-hidden-a", requirement="available")
        r = c.post("/api/stack/subscribe", json={"resource_type": "data_package", "resource_id": a_id}, headers=h)
        assert r.status_code == 200, r.text
        b_id = _grant_package(a_id, requirement="available")
        r = c.post("/api/stack/subscribe", json={"resource_type": "data_package", "resource_id": b_id}, headers=h)
        assert r.status_code == 200, r.text
        for pkg_id in (a_id, b_id):
            data_packages_repo().update(pkg_id, status="draft")
        r = c.delete(f"/api/stack/subscription/data_package/{a_id}", headers=h)
        assert r.status_code == 204
        assert set(user_stack_subscriptions_repo().list_for_user("analyst1", "data_package")) >= {a_id, b_id}

    def test_admin_delete_still_reports_required(self, seeded_app):
        self._hidden_required()
        r = seeded_app["client"].delete(
            "/api/stack/subscription/data_package/hidden-required-pkg",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 400
        assert "cannot_remove_required" in r.text
