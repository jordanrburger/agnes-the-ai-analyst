"""``GET /api/admin/data-packages/{pkg_id}/overview`` — the typed read model
behind the package detail page.

`app.services.package_overview.build_package_overview` is the ONE
computation both this route and the Jinja handler `admin_package_detail`
(`app/web/router.py`) render from — the tests below establish the JSON
contract, and the parity test at the bottom proves the two surfaces agree on
the same package rather than merely both existing.
"""

from __future__ import annotations

import uuid


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _mk_pkg(seeded_app, name: str = "Revenue Core") -> str:
    from src.repositories import data_packages_repo

    return data_packages_repo().create(
        slug=f"pkg-{uuid.uuid4().hex[:8]}",
        name=name,
        description="The canonical revenue tables.",
        icon=None,
        color=None,
        created_by="test",
    )


def _register_table(name: str) -> str:
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    conn = get_system_db()
    repo = TableRegistryRepository(conn)
    table_id = f"tbl_{name}"
    repo.register(
        id=table_id,
        name=name,
        source_type="keboola",
        source_table=f"in.c-test.{name}",
        bucket="in.c-test",
        query_mode="local",
    )
    conn.close()
    return table_id


class TestOverviewEndpointExists:
    def test_unknown_package_is_a_404(self, seeded_app):
        c = seeded_app["client"]
        r = c.get(
            "/api/admin/data-packages/pkg_does_not_exist/overview",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 404
        assert r.json()["detail"] == "data_package_not_found"

    def test_requires_admin(self, seeded_app):
        c = seeded_app["client"]
        pkg_id = _mk_pkg(seeded_app)
        r = c.get(f"/api/admin/data-packages/{pkg_id}/overview", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 403

    def test_anonymous_is_rejected(self, seeded_app):
        c = seeded_app["client"]
        pkg_id = _mk_pkg(seeded_app)
        r = c.get(f"/api/admin/data-packages/{pkg_id}/overview")
        assert r.status_code in (401, 403)


class TestOverviewShape:
    def test_tables_and_sharing_and_delivery(self, seeded_app):
        from src.repositories import data_packages_repo, resource_grants_repo, user_groups_repo

        c = seeded_app["client"]
        auth = _auth(seeded_app["admin_token"])
        pkg_id = _mk_pkg(seeded_app, "Overview Shape")
        table_id = _register_table("overview_shape_tbl")
        data_packages_repo().add_table(pkg_id, table_id, added_by="test")
        everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
        grant_id = resource_grants_repo().create(
            group_id=everyone["id"],
            resource_type="data_package",
            resource_id=pkg_id,
            requirement="required",
            assigned_by="test",
        )
        try:
            r = c.get(f"/api/admin/data-packages/{pkg_id}/overview", headers=auth)
            assert r.status_code == 200
            body = r.json()
            assert body["package"]["id"] == pkg_id
            assert body["package"]["name"] == "Overview Shape"
            assert len(body["tables"]) == 1
            assert body["tables"][0]["name"] == "overview_shape_tbl"
            assert body["tables"][0]["mode"] == {"label": "Synced copy", "word": "local"}
            assert len(body["sharing"]) == 1
            assert body["sharing"][0]["group_name"] == "Everyone"
            assert body["sharing"][0]["requirement"] == "required"
            assert "auto_people" in body["delivery"]
            assert "nothing_to_deliver" in body["delivery"]
            assert body["preview"] is None
            assert body["group"] is None
        finally:
            resource_grants_repo().delete(grant_id)

    def test_from_simulate_resolves_the_preview_person(self, seeded_app):
        c = seeded_app["client"]
        auth = _auth(seeded_app["admin_token"])
        pkg_id = _mk_pkg(seeded_app, "Simulate Lens")
        r = c.get(
            f"/api/admin/data-packages/{pkg_id}/overview?from=simulate&user=admin1",
            headers=auth,
        )
        assert r.status_code == 200
        body = r.json()
        assert body["preview"] is not None
        assert body["preview"]["user_id"] == "admin1"
        assert body["group"] is None

    def test_from_access_resolves_the_group(self, seeded_app):
        from src.repositories import user_groups_repo

        c = seeded_app["client"]
        auth = _auth(seeded_app["admin_token"])
        pkg_id = _mk_pkg(seeded_app, "Access Lens")
        everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
        r = c.get(
            f"/api/admin/data-packages/{pkg_id}/overview?from=access&group={everyone['id']}",
            headers=auth,
        )
        assert r.status_code == 200
        body = r.json()
        assert body["group"] is not None
        assert body["group"]["group_id"] == everyone["id"]
        assert body["preview"] is None

    def test_no_arrival_params_means_no_lens(self, seeded_app):
        c = seeded_app["client"]
        auth = _auth(seeded_app["admin_token"])
        pkg_id = _mk_pkg(seeded_app, "No Lens")
        r = c.get(f"/api/admin/data-packages/{pkg_id}/overview", headers=auth)
        assert r.status_code == 200
        body = r.json()
        assert body["preview"] is None
        assert body["group"] is None


class TestOverviewMatchesTheJinjaPage:
    """The whole point of the lift: the JSON overview and the rendered HTML
    page must agree on the same package, because both come from the same
    `build_package_overview` call."""

    def test_table_and_group_names_agree(self, seeded_app):
        from src.repositories import data_packages_repo, resource_grants_repo, user_groups_repo

        c = seeded_app["client"]
        auth = _auth(seeded_app["admin_token"])
        pkg_id = _mk_pkg(seeded_app, "Parity Check")
        table_id = _register_table("parity_check_tbl")
        data_packages_repo().add_table(pkg_id, table_id, added_by="test")
        everyone = next(g for g in user_groups_repo().list_all() if g["name"] == "Everyone")
        grant_id = resource_grants_repo().create(
            group_id=everyone["id"],
            resource_type="data_package",
            resource_id=pkg_id,
            requirement="available",
            assigned_by="test",
        )
        try:
            api_body = c.get(f"/api/admin/data-packages/{pkg_id}/overview", headers=auth).json()
            # The canonical path is the React shell since the flip; the Jinja render is its twin.
            html = c.get(f"/_legacy/admin/data-packages/{pkg_id}", headers=auth).text
            assert api_body["tables"][0]["name"] in html
            assert api_body["sharing"][0]["group_name"] in html
            assert api_body["package"]["name"] in html
        finally:
            resource_grants_repo().delete(grant_id)


class TestDeliveryFollowsGrantScope:
    """Whether a grant reaches every account is the grant's own ``scope``
    on Postgres, not the name of the group holding it: an unscoped grant on
    the Everyone group reaches that group's members only. Driven through
    fakes so the Postgres row shape (which carries ``scope``) is exercised
    on either test backend."""

    @staticmethod
    def _overview(monkeypatch, grant_scope):
        import src.repositories as repos
        from app.services.package_overview import build_package_overview

        class _Fake:
            def __init__(self, **methods):
                for name, fn in methods.items():
                    setattr(self, name, fn)

        users = [{"id": f"u{i}", "active": True, "last_pull_at": None} for i in range(10)]
        everyone = {"id": "g-everyone", "name": "Everyone", "is_system": True}
        grant = {
            "id": "gr1",
            "group_id": "g-everyone",
            "group_name": "Everyone",
            "resource_id": "pkg1",
            "requirement": "required",
            "scope": grant_scope,
        }
        fakes = {
            "data_packages_repo": _Fake(get=lambda _id: {"id": "pkg1", "name": "P"}, list_tables=lambda _id: []),
            "table_registry_repo": _Fake(list_all=list),
            "sync_state_repo": _Fake(get_all_states=list),
            "user_groups_repo": _Fake(list_all=lambda: [everyone]),
            "user_group_members_repo": _Fake(
                count_members=lambda _gid: 3,
                list_members_for_group=lambda _gid: [{"id": "u0"}, {"id": "u1"}, {"id": "u2"}],
            ),
            "resource_grants_repo": _Fake(list_all=lambda resource_type=None: [grant]),
            "users_repo": _Fake(list_all=lambda: users),
        }
        for name, fake in fakes.items():
            monkeypatch.setattr(repos, name, lambda fake=fake: fake)
        return build_package_overview("pkg1")

    def test_unscoped_grant_on_everyone_reaches_its_members(self, monkeypatch):
        overview = self._overview(monkeypatch, grant_scope=None)
        assert overview.sharing[0].is_everyone is False
        assert overview.delivery.auto_people == 3

    def test_everyone_scoped_grant_reaches_the_whole_roster(self, monkeypatch):
        overview = self._overview(monkeypatch, grant_scope="everyone")
        assert overview.sharing[0].is_everyone is True
        assert overview.delivery.auto_people == 10
