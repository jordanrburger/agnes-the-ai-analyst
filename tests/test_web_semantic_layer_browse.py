"""Read-only browse UI for the semantic layer (wave 4.2 of the 2026-08-14
UI/agent-parity design) — three levels: model list (`/semantic-layer`),
model detail (`/semantic-layer/{slug}?tab=`), object detail
(`/semantic-layer/{slug}/{object_id}`).

RBAC tier mirrors the rest of the read surface in
``app/api/semantic_models.py`` (``tests/test_semantic_models_api.py``): any
authenticated user, filtered through ``_can_read_model`` (a Data Package
grant or a direct ``semantic_model`` grant) — never admin-only, and never a
write affordance anywhere on these three pages (editing is a later
increment).
"""

from __future__ import annotations

import json
from urllib.parse import quote

import pytest

from src.db import get_system_db
from tests._page_refusal import refused_with
from tests.metric_governance_helpers import enable_metric_governance

_SLUG = "retail"


@pytest.fixture(autouse=True)
def _metric_governance_on(e2e_env, monkeypatch):
    enable_metric_governance(monkeypatch)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _document_json(slug: str = _SLUG) -> dict:
    return {
        "semantic_model": [
            {
                "name": slug,
                "description": "Retail domain: orders and customers.",
                "datasets": [
                    {
                        "name": "orders",
                        "source": "db.public.orders",
                        "primary_key": ["order_id"],
                        "description": "Order lines.",
                        "ai_context": {
                            "instructions": "Prefer this dataset for post-checkout analysis.",
                            "synonyms": ["sales orders"],
                            "keywords": ["orders", "revenue"],
                            "anti_keywords": ["refund", "return"],
                            "hints": ["Join via customer_id"],
                            "warnings": ["Excludes refunds"],
                        },
                        "fields": [
                            {"name": "order_id", "datatype": "String", "description": "Primary key of orders."},
                            {
                                "name": "order_date",
                                "datatype": "Date",
                                "dimension": {"is_time": True},
                                "description": "Order date.",
                            },
                            {"name": "region", "datatype": "String", "description": "Sales region."},
                        ],
                    },
                    {"name": "customers", "source": "db.public.customers", "fields": []},
                ],
                "metrics": [
                    {
                        "name": "revenue",
                        "description": "Total order revenue.",
                        "expression": {"dialects": [{"dialect": "duckdb", "expression": "SUM(amount)"}]},
                        "custom_extensions": [{"vendor_name": "agnes", "data": json.dumps({"dataset": "orders"})}],
                    }
                ],
                "relationships": [
                    {
                        "name": "orders_to_customers",
                        "from": "orders",
                        "to": "customers",
                        "from_columns": ["customer_id"],
                        "to_columns": ["customer_id"],
                    }
                ],
                "custom_extensions": [
                    {
                        "vendor_name": "agnes",
                        "data": json.dumps(
                            {
                                "constraints": [
                                    {
                                        "name": "region_filter_required",
                                        "constraint_type": "required_filter",
                                        "rule": "region = 'EU'",
                                        "severity": "error",
                                        "metrics": ["revenue"],
                                    }
                                ],
                                "glossary": [
                                    {
                                        "term": "ARR",
                                        "definition": "Annual recurring revenue.",
                                        "see_also": ["MRR"],
                                    }
                                ],
                            }
                        ),
                    }
                ],
            }
        ]
    }


def _seed_model(
    *,
    id: str = f"manual/_/{_SLUG}",
    slug: str = _SLUG,
    source: str = "manual",
    source_ref: str | None = None,
    status: str = "valid",
    validation_errors=None,
) -> dict:
    """Written straight through the repo (like ``test_semantic_models_api.py``
    ``_upsert_model_with_constraints``) so the fixture can carry
    ``custom_extensions``/``ai_context`` extras without fighting the vendored
    Ossie schema's exact upload shape for those provisional fields."""
    from src.repositories import semantic_model_repo

    return semantic_model_repo().upsert(
        id=id,
        slug=slug,
        name=slug,
        description="Retail domain: orders and customers.",
        document="# fixture, not schema-authored",
        document_json=_document_json(slug) if status != "invalid" else None,
        spec_version="0.2.0.dev0",
        content_hash=f"hash-{slug}",
        source=source,
        source_ref=source_ref,
        status=status,
        validation_errors=validation_errors,
        validated_at=None,
    )


def _grant_model(model_id: str, group_name: str = "Semantic Model Readers") -> None:
    """Mirrors ``test_semantic_models_api.py``'s ``_grant_model`` — a direct
    grant on the model, the narrowest RBAC path this UI's tests need."""
    from src.repositories import resource_grants_repo, user_groups_repo
    from src.repositories.user_group_members import UserGroupMembersRepository

    conn = get_system_db()
    group = user_groups_repo().create(name=group_name, description="", created_by="test")
    gid = group["id"] if isinstance(group, dict) else group
    UserGroupMembersRepository(conn).add_member("analyst1", gid, source="test")
    conn.close()
    resource_grants_repo().create(
        group_id=gid,
        resource_type="semantic_model",
        resource_id=model_id,
        assigned_by="test",
    )


def _seed_metric(name: str = "arr", *, table_name=None) -> None:
    """A flat metric visible to everyone (no table gate when ``table_name`` is
    None) — enough to make the /library Definitions footer render."""
    from src.repositories import metric_repo

    metric_repo().create(
        id=name,
        name=name,
        display_name=name.upper(),
        category="revenue",
        sql="SELECT 1",
        table_name=table_name,
    )


def _seed_document(slug: str, doc: dict, *, source: str = "manual") -> dict:
    """Seed a stored row carrying an arbitrary ``document_json`` (for the
    multi-model / imported-binding cases the shared fixture doesn't cover)."""
    from src.repositories import semantic_model_repo

    return semantic_model_repo().upsert(
        id=f"{source}/_/{slug}",
        slug=slug,
        name=slug,
        description="",
        document="# fixture, not schema-authored",
        document_json=doc,
        spec_version="0.2.0.dev0",
        content_hash=f"hash-{slug}",
        source=source,
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )


class TestSourceRefFilter:
    """#2534: the admin's `/admin/semantic-sources` "N models" link lands on
    every source's models, not just the one that owns them. A `source_ref`
    query param on the Models tab narrows to one configured source."""

    def _seed_source(self, source_id: str = "src-a", name: str = "Analytics git repo") -> None:
        from src.repositories import semantic_source_repo

        semantic_source_repo().create(
            id=source_id,
            kind="git",
            name=name,
            adapter="native",
            config={"repo_url": "https://example.com/repo.git"},
        )


def _overview(seeded_app, path: str, token_key: str = "admin_token"):
    return seeded_app["client"].get(f"/api/semantic-models/{path}", headers=_auth(seeded_app[token_key]))


def _names(body: dict, tab: str) -> list[str]:
    key = "term" if tab == "glossary" else "name"
    return [row[key] for row in body[tab]]


class TestAModelIdPinsWhichSameSlugRowOpens:
    def _two_same_slug_rows(self):
        doc_a = {"semantic_model": [{"name": "older", "datasets": [{"name": "alpha_ds", "fields": []}]}]}
        doc_b = {"semantic_model": [{"name": "newer", "datasets": [{"name": "beta_ds", "fields": []}]}]}
        older = _seed_document("dup", doc_a, source="manual")
        newer = _seed_document("dup", doc_b, source="ossie_git")
        return older, newer

    def test_the_older_row_is_reachable_by_its_id(self, seeded_app):
        older, _ = self._two_same_slug_rows()
        r = _overview(seeded_app, f"dup/overview?model_id={quote(older['id'])}")
        assert r.status_code == 200
        assert _names(r.json(), "datasets") == ["alpha_ds"]
        assert r.json()["model_id"] == older["id"]

    def test_no_model_id_keeps_the_newest_row(self, seeded_app):
        _, newer = self._two_same_slug_rows()
        r = _overview(seeded_app, "dup/overview")
        assert r.status_code == 200
        assert _names(r.json(), "datasets") == ["beta_ds"]
        assert r.json()["model_id"] == newer["id"]

    def test_the_page_serves_the_shell_for_a_pinned_row(self, seeded_app):
        older, _ = self._two_same_slug_rows()
        r = seeded_app["client"].get(
            f"/semantic-layer/dup?model_id={quote(older['id'])}", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200
        assert 'id="agnes-spa"' in r.text

    def test_an_id_whose_slug_does_not_match_the_path_is_not_served(self, seeded_app):
        self._two_same_slug_rows()
        other = _seed_document("elsewhere", {"semantic_model": [{"name": "x", "datasets": []}]}, source="manual")
        path = f"dup?model_id={quote(other['id'])}"
        assert _overview(seeded_app, f"dup/overview?model_id={quote(other['id'])}").status_code == 404
        assert (
            refused_with(seeded_app["client"], f"/semantic-layer/{path}", headers=_auth(seeded_app["admin_token"]))
            == 404
        )

    def test_an_unknown_id_is_a_404_not_a_fall_back_to_the_slug(self, seeded_app):
        self._two_same_slug_rows()
        assert _overview(seeded_app, "dup/overview?model_id=manual/_/no-such-row").status_code == 404
        admin = _auth(seeded_app["admin_token"])
        assert (
            refused_with(seeded_app["client"], "/semantic-layer/dup?model_id=manual/_/no-such-row", headers=admin)
            == 404
        )

    def test_the_pin_does_not_bypass_read_access(self, seeded_app):
        older, _ = self._two_same_slug_rows()
        qs = f"model_id={quote(older['id'])}"
        assert _overview(seeded_app, f"dup/overview?{qs}", "analyst_token").status_code == 404
        assert (
            refused_with(seeded_app["client"], f"/semantic-layer/dup?{qs}", headers=_auth(seeded_app["analyst_token"]))
            == 404
        )


class TestModelPageServesTheSpa:
    def test_the_page_paints_the_detail_sheet(self, seeded_app):
        _seed_model()
        r = seeded_app["client"].get(f"/semantic-layer/{_SLUG}", headers=_auth(seeded_app["admin_token"]))
        assert 'class="page-sheet"' in r.text

    def test_unknown_slug_is_404(self, seeded_app):
        assert (
            refused_with(
                seeded_app["client"], "/semantic-layer/does-not-exist", headers=_auth(seeded_app["admin_token"])
            )
            == 404
        )

    def test_non_admin_without_a_grant_gets_404(self, seeded_app):
        _seed_model()
        assert (
            refused_with(seeded_app["client"], f"/semantic-layer/{_SLUG}", headers=_auth(seeded_app["analyst_token"]))
            == 404
        )

    def test_non_admin_with_a_grant_gets_the_shell(self, seeded_app):
        row = _seed_model()
        _grant_model(row["id"])
        r = seeded_app["client"].get(f"/semantic-layer/{_SLUG}", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200
        assert 'id="agnes-spa"' in r.text

    def test_an_anonymous_visitor_is_sent_to_sign_in(self, seeded_app):
        _seed_model()
        r = seeded_app["client"].get(f"/semantic-layer/{_SLUG}", follow_redirects=False)
        assert r.status_code in (302, 303, 307)
        assert "/login" in r.headers["location"]


class TestModelOverviewTabs:
    @pytest.mark.parametrize(
        "tab,needle",
        [
            ("datasets", "orders"),
            ("metrics", "revenue"),
            ("constraints", "region_filter_required"),
            ("relationships", "orders_to_customers"),
            ("glossary", "ARR"),
        ],
    )
    def test_each_tab_lists_its_objects(self, seeded_app, tab, needle):
        _seed_model()
        r = _overview(seeded_app, f"{_SLUG}/overview?tab={tab}")
        assert r.status_code == 200
        assert r.json()["active_tab"] == tab
        assert needle in _names(r.json(), tab)

    def test_default_tab_is_datasets(self, seeded_app):
        _seed_model()
        assert _overview(seeded_app, f"{_SLUG}/overview").json()["active_tab"] == "datasets"

    def test_q_prefilters_the_active_tab(self, seeded_app):
        _seed_model()
        r = _overview(seeded_app, f"{_SLUG}/overview?tab=datasets&q=customers")
        assert _names(r.json(), "datasets") == ["customers"]
        assert r.json()["q"] == "customers"

    def test_constraints_filter_matches_the_constraints_own_name(self, seeded_app):
        _seed_model()
        r = _overview(seeded_app, f"{_SLUG}/overview?tab=constraints&q=region")
        assert "region_filter_required" in _names(r.json(), "constraints")

    def test_relationships_filter_matches_the_relationships_own_name(self, seeded_app):
        _seed_model()
        r = _overview(seeded_app, f"{_SLUG}/overview?tab=relationships&q=orders_to_customers")
        assert _names(r.json(), "relationships") == ["orders_to_customers"]

    def test_relationship_tab_does_not_link_an_undeclared_dataset(self, seeded_app):
        doc = {
            "semantic_model": [
                {
                    "name": "rel",
                    "datasets": [{"name": "orders", "fields": []}],
                    "relationships": [
                        {"name": "o2g", "from": "orders", "to": "ghost", "from_columns": ["id"], "to_columns": ["id"]}
                    ],
                }
            ]
        }
        _seed_document("rel", doc)
        rel = _overview(seeded_app, "rel/overview?tab=relationships").json()["relationships"][0]
        assert rel["from_linkable"] is True
        assert rel["to_linkable"] is False
        assert rel["to_name"] == "ghost"
        assert _overview(seeded_app, "rel/objects/dataset:ghost").status_code == 404

    def test_metrics_cross_link_resolves_dataset_name_to_its_source_id(self, seeded_app):
        doc = {
            "semantic_model": [
                {
                    "name": "imported",
                    "datasets": [{"name": "Orders", "source": "in.c-main.orders", "fields": []}],
                    "metrics": [
                        {
                            "name": "gross_revenue",
                            "expression": {"dialects": [{"dialect": "duckdb", "expression": "SUM(amount)"}]},
                            "custom_extensions": [
                                {"vendor_name": "AGNES", "data": json.dumps({"dataset": "in.c-main.orders"})}
                            ],
                        },
                        {
                            "name": "net_revenue",
                            "expression": {"dialects": [{"dialect": "duckdb", "expression": "SUM(net)"}]},
                            "custom_extensions": [
                                {"vendor_name": "agnes", "data": json.dumps({"dataset": "in.c-main.orders"})}
                            ],
                        },
                    ],
                }
            ]
        }
        _seed_document("imported", doc, source="keboola_metastore")
        r = _overview(seeded_app, "imported/overview?tab=metrics&q=Orders")
        assert sorted(_names(r.json(), "metrics")) == ["gross_revenue", "net_revenue"]

    def test_multi_model_document_shows_every_models_objects(self, seeded_app):
        doc = {
            "semantic_model": [
                {
                    "name": "a",
                    "datasets": [{"name": "alpha", "fields": []}],
                    "metrics": [
                        {"name": "m_alpha", "expression": {"dialects": [{"dialect": "duckdb", "expression": "1"}]}}
                    ],
                },
                {
                    "name": "b",
                    "datasets": [{"name": "beta", "fields": []}],
                    "metrics": [
                        {"name": "m_beta", "expression": {"dialects": [{"dialect": "duckdb", "expression": "1"}]}}
                    ],
                    "custom_extensions": [
                        {
                            "vendor_name": "AGNES",
                            "data": json.dumps({"constraints": [{"name": "c_beta", "metrics": ["m_beta"]}]}),
                        }
                    ],
                },
            ]
        }
        _seed_document("multi", doc)
        assert _names(_overview(seeded_app, "multi/overview?tab=datasets").json(), "datasets") == ["alpha", "beta"]
        assert _names(_overview(seeded_app, "multi/overview?tab=metrics").json(), "metrics") == ["m_alpha", "m_beta"]
        assert _names(_overview(seeded_app, "multi/overview?tab=constraints").json(), "constraints") == ["c_beta"]

    def test_shared_slug_drills_into_the_row_the_caller_can_read(self, seeded_app):
        doc_a = {"semantic_model": [{"name": "A", "datasets": [{"name": "alpha_ds", "fields": []}]}]}
        doc_b = {"semantic_model": [{"name": "B", "datasets": [{"name": "beta_ds", "fields": []}]}]}
        a = _seed_document("dup", doc_a, source="manual")
        _seed_document("dup", doc_b, source="ossie_git")
        _grant_model(a["id"])
        r = _overview(seeded_app, "dup/overview", "analyst_token")
        assert r.status_code == 200
        assert _names(r.json(), "datasets") == ["alpha_ds"]
        page = seeded_app["client"].get("/semantic-layer/dup", headers=_auth(seeded_app["analyst_token"]))
        assert page.status_code == 200

    @pytest.mark.parametrize("tab", ["datasets", "metrics", "constraints", "relationships", "glossary"])
    def test_a_filter_that_matches_nothing_leaves_the_tab_count_standing(self, seeded_app, tab):
        _seed_model()
        body = _overview(seeded_app, f"{_SLUG}/overview?tab={tab}&q=no_such_thing_at_all").json()
        assert body[tab] == []
        assert body["counts"][tab] > 0

    @pytest.mark.parametrize("tab", ["datasets", "metrics", "constraints", "relationships", "glossary"])
    def test_an_empty_collection_counts_zero(self, seeded_app, tab):
        _seed_document(
            "blank", {"semantic_model": [{"name": "blank", "datasets": [], "metrics": [], "relationships": []}]}
        )
        body = _overview(seeded_app, f"blank/overview?tab={tab}&q=anything").json()
        assert body[tab] == []
        assert body["counts"][tab] == 0

    def test_detach_is_unavailable_on_the_duckdb_backend(self, seeded_app, monkeypatch):
        import src.repositories as repos

        monkeypatch.setattr(repos, "use_pg", lambda: False)
        _seed_model(id="manual/_/imp", slug="imp_retail", source="keboola_metastore")
        body = _overview(seeded_app, "imp_retail/overview").json()
        assert body["is_imported"] is True
        assert body["detach_available"] is False

    def test_detach_is_available_on_the_pg_backend(self, seeded_app, monkeypatch):
        import app.web.route_helpers as route_helpers
        import src.repositories as repos
        from app.services.semantic_model_overview import build_semantic_model_overview

        row = _seed_model(id="manual/_/imp2", slug="imp_retail2", source="keboola_metastore")
        conn = get_system_db()
        monkeypatch.setattr(route_helpers, "readable_model_for_link", lambda slug, model_id, user, conn: row)
        duckdb_metrics = repos.metric_repo()
        monkeypatch.setattr(repos, "metric_repo", lambda: duckdb_metrics)
        monkeypatch.setattr(repos, "use_pg", lambda: True)
        try:
            overview = build_semantic_model_overview(
                "imp_retail2",
                tab="datasets",
                q="",
                model_id="",
                user={"id": "admin1", "email": "admin@test.com", "is_admin": True},
                conn=conn,
            )
        finally:
            conn.close()
        assert overview.detach_available is True


class TestLibraryStatesTheModelCount:
    """#2200 — the Definitions strip names the models, not only their contents.

    The models stopped being ROWS on /library (#2069) and should stay gone:
    a document is not a peer of the things you install. What went with the
    rows was the WORD. The sentence counted metrics and glossary terms, and
    under the rail this strip is the only entrance to /semantic-layer — so an
    instance holding imported documents mentioned them nowhere a reader could
    see, and the "Semantic models" tab existed for readers with no reason to
    look for it.

    The count is caller-scoped, so the primary case is a NON-ADMIN holding a
    grant on one of two models; the admin case is its positive control.
    """

    def _counts(self, body: str) -> str:
        """The strip's counts SPAN, not the page. The clause has to read as
        part of that one sentence — a page-wide substring search would pass on
        a match anywhere in the document."""
        after_attr = body.split('class="lib-defs__counts"', 1)[1]
        return after_attr.split(">", 1)[1].split("</span>", 1)[0]


class TestFlatProjectionTabsFold:
    """N5 (issue #1707): the flat projection folds into the model list.

    ``/catalog/semantics`` and ``/semantic-layer`` were two pages over one
    semantic layer, and the split was not a distinction a reader could make
    in advance: "metrics" lived on one, "the model those metrics came from"
    on the other, and each page's way to the other was a single prose link.
    The flat registry is now two more TABS of the model list — **All
    metrics** and **All glossary** — and the old URL is a 308 so every
    bookmark, chat citation and skill reference still lands.

    The tabs read the SAME ``metric_definitions`` / ``glossary_terms``
    projections the flat page read, which is why this is a fold and not a
    deletion: those tables carry metrics from every writer, including ones
    with no Ossie document behind them, and those rows exist on no model
    card.
    """

    def _get(self, seeded_app, path: str, token: str = "admin_token", **kw):
        return seeded_app["client"].get(path, headers=_auth(seeded_app[token]), **kw)

    # ── The redirect ──────────────────────────────────────────────────────
    def test_the_old_url_is_a_permanent_redirect_to_the_metrics_tab(self, seeded_app):
        r = self._get(seeded_app, "/catalog/semantics", follow_redirects=False)
        assert r.status_code == 307, r.text
        assert r.headers["location"] == "/semantic-layer?legacy=1"

    def test_the_redirect_carries_the_deep_links_filter_term(self, seeded_app):
        """#1850's back links are ``?q=<name>#metrics``. The fragment never
        reaches the server, so the TAB has to ride the query string and ``q``
        has to survive — otherwise the reader lands on an unfiltered list."""
        r = self._get(seeded_app, "/catalog/semantics?q=revenue", follow_redirects=False)
        assert r.status_code == 307
        location = r.headers["location"]
        assert "legacy=1" in location
        assert "q=revenue" in location

    def test_an_explicit_tab_on_the_old_url_is_not_overwritten(self, seeded_app):
        r = self._get(seeded_app, "/catalog/semantics?tab=all_glossary", follow_redirects=False)
        assert r.status_code == 307
        assert r.headers["location"] == "/semantic-layer?tab=all_glossary"

    def test_following_the_redirect_lands_on_the_legacy_bridge(self, seeded_app):
        _seed_metric("arr")
        r = self._get(seeded_app, "/catalog/semantics?q=arr")
        assert r.status_code == 200
        assert r.url.path == "/semantic-layer"
        assert r.url.params.get("legacy") == "1"
        assert r.url.params.get("q") == "arr"


def _seed_model_declaring(slug: str, term: str) -> None:
    """A stored model whose AGNES extension declares one glossary term."""
    from src.repositories import semantic_model_repo

    doc = _document_json(slug)
    doc["semantic_model"][0].setdefault("custom_extensions", []).append(
        {"vendor_name": "agnes", "data": json.dumps({"glossary": [{"term": term, "definition": "x"}]})}
    )
    semantic_model_repo().upsert(
        id=f"manual/_/{slug}",
        slug=slug,
        name=slug,
        description="Fixture.",
        document="# fixture",
        document_json=doc,
        spec_version="0.2.0.dev0",
        content_hash=f"hash-{slug}",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )


def _object_api(seeded_app, path: str, token_key: str = "admin_token"):
    return seeded_app["client"].get(f"/api/semantic-models/{path}", headers=_auth(seeded_app[token_key]))


class TestObjectPageServesTheSpa:
    def test_the_object_page_paints_the_detail_sheet(self, seeded_app):
        _seed_model()
        r = seeded_app["client"].get(
            f"/semantic-layer/{_SLUG}/dataset:orders", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200
        assert 'class="page-sheet"' in r.text

    @pytest.mark.parametrize("object_id", ["bogus:orders", "dataset:does-not-exist"])
    def test_an_unknown_object_is_a_404_not_a_shell(self, seeded_app, object_id):
        _seed_model()
        path = f"/semantic-layer/{_SLUG}/{object_id}"
        assert refused_with(seeded_app["client"], path, headers=_auth(seeded_app["admin_token"])) == 404

    def test_non_admin_without_a_grant_gets_404(self, seeded_app):
        _seed_model()
        path = f"/semantic-layer/{_SLUG}/dataset:orders"
        assert refused_with(seeded_app["client"], path, headers=_auth(seeded_app["analyst_token"])) == 404

    def test_non_admin_with_a_grant_gets_the_shell(self, seeded_app):
        row = _seed_model()
        _grant_model(row["id"])
        r = seeded_app["client"].get(
            f"/semantic-layer/{_SLUG}/dataset:orders", headers=_auth(seeded_app["analyst_token"])
        )
        assert r.status_code == 200
        assert 'id="agnes-spa"' in r.text

    def test_an_anonymous_visitor_is_sent_to_sign_in(self, seeded_app):
        _seed_model()
        client = seeded_app["client"]
        client.cookies.clear()
        r = client.get(f"/semantic-layer/{_SLUG}/dataset:orders", follow_redirects=False)
        assert r.status_code in (302, 303, 401)
        assert 'id="agnes-spa"' not in r.text

    def test_a_model_id_pin_decides_which_row_the_shell_guards(self, seeded_app):
        older = _seed_document("dup", {"semantic_model": [{"name": "older", "datasets": [{"name": "alpha_ds"}]}]})
        _seed_document(
            "dup", {"semantic_model": [{"name": "newer", "datasets": [{"name": "beta_ds"}]}]}, source="ossie_git"
        )
        other = _seed_document("elsewhere", {"semantic_model": [{"name": "x", "datasets": []}]})
        c = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])
        assert (
            refused_with(c, f"/semantic-layer/dup/dataset:alpha_ds?model_id={quote(older['id'])}", headers=headers)
            is None
        )
        assert (
            refused_with(c, f"/semantic-layer/dup/dataset:alpha_ds?model_id={quote(other['id'])}", headers=headers)
            == 404
        )

    def test_an_object_name_with_a_slash_is_reachable(self, seeded_app):
        doc = {
            "semantic_model": [
                {
                    "name": "gl",
                    "datasets": [{"name": "orders", "fields": []}],
                    "custom_extensions": [
                        {
                            "vendor_name": "AGNES",
                            "data": json.dumps(
                                {
                                    "glossary": [
                                        {"term": "ARR/MRR", "definition": "Recurring revenue, annual or monthly."}
                                    ]
                                }
                            ),
                        }
                    ],
                }
            ]
        }
        _seed_document("gl", doc)
        c = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])
        assert c.get("/semantic-layer/gl/glossary:ARR/MRR", headers=headers).status_code == 200
        api = c.get("/api/semantic-models/gl/objects/glossary:ARR/MRR", headers=headers)
        assert api.status_code == 200
        assert api.json()["glossary"]["definition"] == "Recurring revenue, annual or monthly."


class TestObjectDetailApi:
    def test_a_dataset_carries_its_fields_and_all_five_ai_groups(self, seeded_app):
        _seed_model()
        r = _object_api(seeded_app, f"{_SLUG}/objects/dataset:orders")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["object_type"] == "dataset"
        fields = {f["name"]: f for f in body["dataset"]["fields"]}
        assert {"order_id", "order_date"} <= set(fields)
        assert fields["order_id"]["description"] == "Primary key of orders."
        ai = body["ai"]
        assert "refund" in ai["anti_keywords"]
        assert "sales orders" in ai["synonyms"]
        assert any("Join via customer_id" in h for h in ai["hints"])
        assert any("Excludes refunds" in w for w in ai["warnings"])

    def test_missing_anti_keywords_read_as_an_empty_group(self, seeded_app):
        doc = _document_json("no_anti")
        del doc["semantic_model"][0]["datasets"][0]["ai_context"]["anti_keywords"]
        _seed_document("no_anti", doc)
        r = _object_api(seeded_app, "no_anti/objects/dataset:orders")
        assert r.status_code == 200, r.text
        assert r.json()["ai"]["anti_keywords"] == []

    def test_a_metric_carries_its_sql_and_dialect(self, seeded_app):
        _seed_model()
        r = _object_api(seeded_app, f"{_SLUG}/objects/metric:revenue")
        assert r.status_code == 200, r.text
        expressions = r.json()["metric"]["expressions"]
        assert any(e["dialect"].lower() == "duckdb" and "SUM(amount)" in e["expression"] for e in expressions)

    def test_an_unknown_dialect_metric_is_browsable_and_marked_as_warehouse_sql(self, seeded_app):
        doc = _document_json("unknown_dialect")
        doc["semantic_model"][0]["custom_extensions"].append(
            {
                "vendor_name": "AGNES",
                "data": json.dumps(
                    {"unknown_dialect_metrics": [{"name": "arr", "sql": "APPROX_TOP_K(a, 3)", "dataset": "orders"}]}
                ),
            }
        )
        _seed_document("unknown_dialect", doc)
        overview = _overview(seeded_app, "unknown_dialect/overview?tab=metrics").json()
        assert overview["counts"]["metrics"] == 2
        listed = {m["name"]: m for m in overview["metrics"]}
        assert listed["arr"]["dialects"] == ["warehouse (unknown dialect)"]
        assert listed["arr"]["dataset"] == "orders"
        detail = _object_api(seeded_app, "unknown_dialect/objects/metric:arr")
        assert detail.status_code == 200, detail.text
        assert detail.json()["metric"]["expressions"] == [
            {"dialect": "warehouse (unknown dialect)", "expression": "APPROX_TOP_K(a, 3)"}
        ]

    def test_a_relationship_links_both_declared_sides(self, seeded_app):
        _seed_model()
        r = _object_api(seeded_app, f"{_SLUG}/objects/relationship:orders_to_customers")
        assert r.status_code == 200, r.text
        rel = r.json()["relationship"]
        assert (rel["from_name"], rel["to_name"]) == ("orders", "customers")
        assert rel["from_linked"] and rel["to_linked"]

    def test_a_relationship_keeps_its_ai_instructions_and_examples(self, seeded_app):
        doc = {
            "semantic_model": [
                {
                    "name": "rels",
                    "datasets": [{"name": "orders", "fields": []}, {"name": "customers", "fields": []}],
                    "relationships": [
                        {
                            "name": "o2c",
                            "from": "orders",
                            "to": "customers",
                            "from_columns": ["customer_id"],
                            "to_columns": ["customer_id"],
                            "ai_context": {
                                "instructions": "Join orders to customers on customer_id, never on email.",
                                "examples": ["orders.customer_id = customers.customer_id"],
                            },
                        }
                    ],
                }
            ]
        }
        _seed_document("rels", doc)
        r = _object_api(seeded_app, "rels/objects/relationship:o2c")
        assert r.status_code == 200, r.text
        ai = r.json()["ai"]
        assert "never on email" in ai["instructions"]
        assert ai["examples"] == ["orders.customer_id = customers.customer_id"]

    def test_untyped_extension_values_read_as_strings(self, seeded_app):
        doc = {
            "semantic_model": [
                {
                    "name": "untyped",
                    "datasets": [{"name": "orders", "fields": []}],
                    "custom_extensions": [
                        {
                            "vendor_name": "AGNES",
                            "data": json.dumps(
                                {
                                    "constraints": [
                                        {"name": 404, "constraint_type": 7, "description": 12, "rule": "x > 0"}
                                    ],
                                    "glossary": [{"term": 2026, "definition": "Fiscal year.", "description": 3}],
                                }
                            ),
                        }
                    ],
                }
            ]
        }
        _seed_document("untyped", doc)
        constraint = _object_api(seeded_app, "untyped/objects/constraint:404")
        assert constraint.status_code == 200
        body = constraint.json()
        assert body["object_name"] == "404"
        assert body["description"] == "12"
        assert body["constraint"]["constraint_type"] == "7"
        glossary = _object_api(seeded_app, "untyped/objects/glossary:2026")
        assert glossary.status_code == 200
        assert glossary.json()["object_name"] == "2026"

    def test_an_imported_model_states_its_source(self, seeded_app):
        _seed_model(id="manual/_/kb3", slug="kb_retail3", source="keboola_metastore", source_ref="workspace-1")
        r = _object_api(seeded_app, "kb_retail3/objects/dataset:orders")
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["is_imported"] is True
        assert body["source_label"] == "Keboola"
        assert body["source_ref"] == "workspace-1"
        assert body["sync_mode"] == "synced"

    def test_a_native_model_is_not_imported_and_has_no_source_ref(self, seeded_app):
        _seed_model()
        body = _object_api(seeded_app, f"{_SLUG}/objects/dataset:orders").json()
        assert body["is_imported"] is False
        assert body["source_ref"] is None

    def test_a_detached_model_reads_as_detached(self, seeded_app, monkeypatch):
        import app.web.route_helpers as route_helpers

        _seed_model()
        real = route_helpers.readable_model_by_slug

        def _detached(slug, user, conn):
            row = real(slug, user, conn)
            return None if row is None else {**row, "sync_mode": "detached"}

        monkeypatch.setattr(route_helpers, "readable_model_by_slug", _detached)
        assert _object_api(seeded_app, f"{_SLUG}/objects/dataset:orders").json()["sync_mode"] == "detached"

    def test_a_model_id_pin_opens_the_older_same_slug_row(self, seeded_app):
        older = _seed_document("dup", {"semantic_model": [{"name": "older", "datasets": [{"name": "alpha_ds"}]}]})
        _seed_document(
            "dup", {"semantic_model": [{"name": "newer", "datasets": [{"name": "beta_ds"}]}]}, source="ossie_git"
        )
        pinned = _object_api(seeded_app, f"dup/objects/dataset:alpha_ds?model_id={quote(older['id'])}")
        assert pinned.status_code == 200, pinned.text
        assert pinned.json()["object_name"] == "alpha_ds"

    @pytest.mark.parametrize("object_id", ["bogus:orders", "dataset:does-not-exist"])
    def test_an_unknown_object_is_a_404(self, seeded_app, object_id):
        _seed_model()
        assert _object_api(seeded_app, f"{_SLUG}/objects/{object_id}").status_code == 404

    def test_non_admin_without_a_grant_gets_404(self, seeded_app):
        _seed_model()
        assert _object_api(seeded_app, f"{_SLUG}/objects/dataset:orders", "analyst_token").status_code == 404


class TestRegistryBackLink:
    def _seed_projected_metric(self, **extra) -> None:
        from src.repositories import metric_repo

        metric_repo().create(
            id=f"manual/_/{_SLUG}/revenue",
            name="revenue",
            display_name="Revenue",
            category=_SLUG,
            sql=extra.pop("sql", "SELECT SUM(amount) FROM orders"),
            source="manual",
            **extra,
        )

    def test_a_projected_metric_links_back_to_its_registry_row(self, seeded_app):
        _seed_model()
        self._seed_projected_metric()
        r = _object_api(seeded_app, f"{_SLUG}/objects/metric:revenue")
        assert r.status_code == 200, r.text
        assert r.json()["registry_href"] == f"/metric-catalog/manual/_/{_SLUG}/revenue"

    def test_no_back_link_when_the_metric_never_projected(self, seeded_app):
        _seed_model()
        assert _object_api(seeded_app, f"{_SLUG}/objects/metric:revenue").json()["registry_href"] is None

    def test_no_back_link_when_the_registry_row_is_rbac_hidden(self, seeded_app):
        from src.repositories import table_registry_repo

        row = _seed_model()
        _grant_model(row["id"])
        table_registry_repo().register(
            id="orders_tbl",
            name="orders_tbl",
            description="test table",
            source_type="keboola",
            query_mode="materialized",
        )
        self._seed_projected_metric(sql="SELECT SUM(amount) FROM orders_tbl", table_name="orders_tbl")
        r = _object_api(seeded_app, f"{_SLUG}/objects/metric:revenue", "analyst_token")
        assert r.status_code == 200, r.text
        assert r.json()["registry_href"] is None

    def test_a_non_metric_object_carries_no_registry_link(self, seeded_app):
        _seed_model()
        self._seed_projected_metric()
        assert _object_api(seeded_app, f"{_SLUG}/objects/dataset:orders").json()["registry_href"] is None
