"""``GET /api/admin/data-packages/overview`` — the typed read model behind the
admin index of every Data Package and Memory Domain.

`app.services.data_packages_overview` is the ONE computation behind this route.
The tests below pin the JSON contract, that the literal `/overview` segment
never shadows (or is shadowed by) `/{pkg_id}`, and that the canonical page path
serves the React shell.
"""

from __future__ import annotations

import uuid


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _mk_pkg(name: str = "Revenue", description: str = "Money in", category: str | None = "Finance") -> str:
    from src.repositories import data_packages_repo

    repo = data_packages_repo()
    pkg_id = repo.create(
        slug=f"pkg-{uuid.uuid4().hex[:8]}",
        name=name,
        description=description,
        icon=None,
        color=None,
        created_by="test",
    )
    if category is not None:
        repo.update(pkg_id, category=category)
    return pkg_id


def _register_table(name: str, query_mode: str = "local") -> str:
    from src.repositories import table_registry_repo

    table_id = f"tbl_{name}_{uuid.uuid4().hex[:6]}"
    table_registry_repo().register(
        id=table_id,
        name=name,
        source_type="keboola",
        source_table=f"in.c-test.{name}",
        bucket="in.c-test",
        query_mode=query_mode,
    )
    return table_id


def _overview(seeded_app) -> dict:
    r = seeded_app["client"].get("/api/admin/data-packages/overview", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200, r.text
    return r.json()


class TestContract:
    def test_top_level_shape(self, seeded_app):
        assert set(_overview(seeded_app)) == {"packages", "domains", "unpackaged_tables"}

    def test_a_package_row(self, seeded_app):
        pkg_id = _mk_pkg()
        pkg = next(p for p in _overview(seeded_app)["packages"] if p["id"] == pkg_id)
        assert pkg["name"] == "Revenue"
        assert pkg["description"] == "Money in"
        assert pkg["category"] == "Finance"
        assert pkg["table_count"] == 0
        assert pkg["source_types"] == []
        assert pkg["drilldown_url"] == f"/admin/data-packages/{pkg_id}"
        assert pkg["sharing"] == []

    def test_an_undescribed_package_carries_the_text_the_page_shows(self, seeded_app):
        """The Jinja card falls back to a generated sentence; the model carries
        the same sentence so the React twin need not re-derive it."""
        pkg_id = _mk_pkg(name="Bare", description="", category=None)
        pkg = next(p for p in _overview(seeded_app)["packages"] if p["id"] == pkg_id)
        assert pkg["description"] == "0 tables. Keep a local copy so `agnes pull` syncs the data to your workspace."
        assert pkg["category"] is None

    def test_description_helpers_fall_back_to_the_card_sentence(self):
        from app.services.data_packages_overview import domain_description, package_description

        assert domain_description(None, "Sales") == "Curated knowledge for the Sales domain."
        assert domain_description("Own text", "Sales") == "Own text"
        assert package_description("", 1).startswith("1 table. ")

    def test_table_count_and_source_types(self, seeded_app):
        from src.repositories import data_packages_repo

        pkg_id = _mk_pkg()
        tid = _register_table("orders")
        data_packages_repo().add_table(pkg_id, tid, added_by="test")
        body = _overview(seeded_app)
        pkg = next(p for p in body["packages"] if p["id"] == pkg_id)
        assert pkg["table_count"] == 1
        assert pkg["source_types"] == ["keboola"]
        assert tid not in {t["id"] for t in body["unpackaged_tables"]}

    def test_sharing_rows(self, seeded_app):
        from src.repositories import resource_grants_repo, user_groups_repo

        pkg_id = _mk_pkg()
        everyone = next(g for g in user_groups_repo().list_all() if g.get("is_system") and g["name"] == "Everyone")
        grant_id = resource_grants_repo().create(
            group_id=everyone["id"],
            resource_type="data_package",
            resource_id=pkg_id,
            requirement="required",
        )
        pkg = next(p for p in _overview(seeded_app)["packages"] if p["id"] == pkg_id)
        assert pkg["sharing"] == [
            {
                "grant_id": grant_id,
                "group_id": everyone["id"],
                "group_name": "Everyone",
                "requirement": "required",
            }
        ]

    def test_an_ungranted_package_has_no_sharing_rows(self, seeded_app):
        pkg_id = _mk_pkg()
        pkg = next(p for p in _overview(seeded_app)["packages"] if p["id"] == pkg_id)
        assert pkg["sharing"] == []

    def test_a_mixed_tier_package_lists_both_requirements(self, seeded_app):
        from src.repositories import resource_grants_repo, user_groups_repo

        pkg_id = _mk_pkg()
        groups = user_groups_repo()
        grants = resource_grants_repo()
        for name, requirement in (("Everyone", "available"), ("Admin", "required")):
            grants.create(
                group_id=groups.get_by_name(name)["id"],
                resource_type="data_package",
                resource_id=pkg_id,
                requirement=requirement,
            )
        pkg = next(p for p in _overview(seeded_app)["packages"] if p["id"] == pkg_id)
        assert {row["requirement"] for row in pkg["sharing"]} == {"available", "required"}

    def test_packages_sort_by_name(self, seeded_app):
        _mk_pkg(name="Zeta")
        _mk_pkg(name="Alpha")
        names = [p["name"] for p in _overview(seeded_app)["packages"]]
        assert names == sorted(names)

    def test_domain_counts_come_from_the_grouped_query(self, seeded_app, monkeypatch):
        """Counts only: one grouped query, never a per-domain item-body load
        (which scaled the page with the knowledge base). A domain the grouped
        query omits has no items and reads 0 / 0."""
        import src.repositories as repos

        make = repos.memory_domains_repo
        dom_id = make().create(
            name="Counted",
            slug=f"dom-{uuid.uuid4().hex[:8]}",
            description=None,
            icon=None,
            color=None,
            created_by="test",
        )
        empty_id = make().create(
            name="Uncounted",
            slug=f"dom-{uuid.uuid4().hex[:8]}",
            description=None,
            icon=None,
            color=None,
            created_by="test",
        )

        def _no_body_load(*_a, **_kw):
            raise AssertionError("the index must not load item bodies to count them")

        def _repo():
            r = make()
            monkeypatch.setattr(r, "count_items_by_domain", lambda: {dom_id: (3, 1)})
            monkeypatch.setattr(r, "list_items_of_domain", _no_body_load)
            return r

        monkeypatch.setattr(repos, "memory_domains_repo", _repo)
        domains = {d["id"]: d for d in _overview(seeded_app)["domains"]}
        assert (domains[dom_id]["items_count"], domains[dom_id]["required_count"]) == (3, 1)
        assert (domains[empty_id]["items_count"], domains[empty_id]["required_count"]) == (0, 0)

    def test_packages_past_the_default_page_keep_their_facts(self, seeded_app, monkeypatch):
        """`list()` defaults to 200 rows; the inventory joins its facts to
        `browse_admin`'s entries by id, so it must read as far as that does."""
        from src.repositories import data_packages_repo

        seen: dict = {}
        cls = type(data_packages_repo())
        real = cls.list

        def _spy(self, *a, **kw):
            seen.setdefault("limit", kw.get("limit"))
            return real(self, *a, **kw)

        monkeypatch.setattr(cls, "list", _spy)
        _overview(seeded_app)
        assert (seen["limit"] or 0) >= 100000

    def test_unpackaged_tray_applies_the_distributable_fold(self, seeded_app):
        local = _register_table("loose_local")
        remote = _register_table("loose_remote", query_mode="remote")
        ids = {t["id"] for t in _overview(seeded_app)["unpackaged_tables"]}
        assert local in ids
        assert remote not in ids


class TestRouting:
    def test_admin_only(self, seeded_app):
        r = seeded_app["client"].get("/api/admin/data-packages/overview", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 403

    def test_does_not_shadow_package_detail(self, seeded_app):
        pkg_id = _mk_pkg()
        r = seeded_app["client"].get(f"/api/admin/data-packages/{pkg_id}", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert r.json()["id"] == pkg_id


class TestPage:
    def test_the_canonical_path_serves_the_spa_shell(self, seeded_app):
        r = seeded_app["client"].get("/admin/data-packages", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200, r.text
        assert 'id="agnes-spa"' in r.text and 'id="agnes-bootstrap"' in r.text

    def test_a_non_admin_is_refused(self, seeded_app):
        r = seeded_app["client"].get("/admin/data-packages", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 403
