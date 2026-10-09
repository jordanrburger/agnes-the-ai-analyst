"""The flat semantic projection — business metrics from `metric_definitions`
plus the glossary from `glossary_terms` (both already shipped via
`GET /api/metrics` and `GET /api/glossary*`). Analyst-facing tier
(get_current_user, no admin gate) — mirrors the RBAC tier of the underlying
REST endpoints and of /catalog itself. Picks up issue #853 plus the glossary.

It used to be its own page at `GET /catalog/semantics`. Since #1707 N5 it is
two TABS of the model list (`/semantic-layer?tab=all_metrics|all_glossary`)
and the old URL is a 308 onto the first of them. Most of this file still
drives the page through `/catalog/semantics` on purpose: following the
redirect is what proves the fold preserved the behaviour rather than
approximating it. Tests that were about the STANDALONE page's shell — its
back link out, its client-side tab row — are gone with the shell; the fold's
own contract (the redirect, the tab strip, the deep link's URL shape) lives
in tests/test_web_semantic_layer_browse.py::TestFlatProjectionTabsFold.
"""

from __future__ import annotations


def _direct_key() -> str:
    """The route's own key for "declared by no document", so a test asserting
    what that option counts cannot drift from the value it counts under.

    Imported inside the call, not at module scope: importing `app.web.router`
    at collection time pulls the route module in ahead of the app factory the
    `seeded_app` fixture builds, and the half-initialised FastAPI/pydantic
    models that leaves behind fail the fixture's own build with a
    `TypeAdapter` error on an unrelated header parameter."""
    from app.web.router import _DIRECT_KEY

    return _DIRECT_KEY


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _seed_model(slug: str = "retail", **doc) -> None:
    """A minimal readable semantic model, written straight through the repo so a
    test can assert on the Semantic models tab without fighting the vendored
    Ossie schema's upload shape."""
    from src.repositories import semantic_model_repo

    semantic_model_repo().upsert(
        id=f"manual/_/{slug}",
        slug=slug,
        name=slug,
        description="Orders and customers.",
        document="# fixture, not schema-authored",
        document_json={"semantic_model": [dict({"name": slug, "datasets": []}, **doc)]},
        spec_version="0.2.0.dev0",
        content_hash=f"hash-{slug}",
        source="manual",
        source_ref=None,
        status="valid",
        validation_errors=None,
        validated_at=None,
    )


def _make_metric(**overrides) -> dict:
    from src.repositories import metric_repo

    defaults = {
        "id": "revenue/mrr",
        "name": "mrr",
        "display_name": "Monthly Recurring Revenue",
        "category": "revenue",
        "sql": "SELECT SUM(mrr_amount) AS mrr FROM subscriptions",
        "description": "Total MRR from active subscriptions.",
    }
    defaults.update(overrides)
    return metric_repo().create(**defaults)


class TestCatalogSemanticsAuth:
    def test_unauthenticated_redirects(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/catalog/semantics", follow_redirects=False)
        assert resp.status_code in (302, 303, 307)

    def test_analyst_can_load_page(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        assert resp.status_code == 200

    def test_admin_can_also_load_page(self, seeded_app):
        """Not admin-gated (matches GET /api/metrics / GET /api/glossary — both
        get_current_user-only), but an admin should be able to load it too."""
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        assert resp.status_code == 200


class TestCatalogSemanticsContent:

    def test_metrics_grouped_by_category(self, seeded_app):
        _make_metric(id="revenue/mrr", name="mrr", category="revenue")
        _make_metric(
            id="engagement/dau",
            name="dau",
            display_name="Daily Active Users",
            category="engagement",
            sql="SELECT COUNT(DISTINCT user_id) FROM events",
        )
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        body = resp.text
        assert "revenue" in body
        assert "engagement" in body
        assert "Daily Active Users" in body

    def test_join_tag_shown_for_relationship_metrics(self, seeded_app):
        from src.db import get_system_db
        from src.repositories import table_registry_repo
        from tests.conftest import grant_table_via_package

        conn = get_system_db()
        for tid in ("orders", "order_items"):
            table_registry_repo().register(
                id=tid,
                name=tid,
                description="test table",
                source_type="keboola",
                query_mode="materialized",
            )
            grant_table_via_package(conn, tid, "analyst1")
        conn.close()

        _make_metric(
            id="sales/attach_rate",
            name="attach_rate",
            display_name="Attach Rate",
            category="sales",
            tables=["orders", "order_items"],
            sql="SELECT * FROM orders JOIN order_items USING (order_id)",
        )
        _make_metric(
            id="sales/order_count",
            name="order_count",
            display_name="Order Count",
            category="sales",
            table_name="orders",
            sql="SELECT COUNT(*) FROM orders",
        )
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        body = resp.text
        assert ">JOIN<" in body

    def test_accordion_detail_has_full_sql_and_extras(self, seeded_app):
        full_sql = "SELECT DATE_TRUNC('month', billing_date) AS m, SUM(mrr_amount) AS mrr FROM subscriptions GROUP BY 1"
        _make_metric(
            sql=full_sql,
            synonyms=["monthly_revenue"],
            notes=["Excludes one-time fees"],
        )
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        body = resp.text
        # Jinja HTML-escapes the SQL (correct — it renders inside <code>);
        # single quotes come out as &#39;, everything else round-trips as-is.
        assert full_sql.replace("'", "&#39;") in body
        assert "monthly_revenue" in body
        assert "Excludes one-time fees" in body

    def test_source_badge_mapping(self, seeded_app):
        _make_metric(id="a/1", name="a1", category="a", source="manual")
        _make_metric(id="a/2", name="a2", category="a", source="yaml_import")
        _make_metric(id="a/3", name="a3", category="a", source="openmetadata")
        _make_metric(id="a/4", name="a4", category="a", source="keboola_semantic_layer")
        _make_metric(id="a/5", name="a5", category="a", source="some_future_source")
        # The post-flat-table-cutover Keboola writer source must badge exactly
        # like the retired one (src.semantic.keboola_sources).
        _make_metric(id="a/6", name="a6", category="a", source="keboola_metastore")
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        body = resp.text
        # 4-slot vocabulary: keboola_semantic_layer/keboola_metastore ->
        # success, yaml_import -> info, openmetadata -> warn, manual + unknown
        # -> neutral (no accent). Two occurrences, one per Keboola row: the
        # third used to come from the client-side `sourceBadge()` JS literal,
        # a second copy of this vocabulary that went with the fetched glossary
        # cards. One definition now, in the template macro.
        assert body.count("badge--success") == 2
        assert "badge--info" in body
        assert "badge--warn" in body

    def test_the_glossary_is_server_rendered_under_one_bound(self, seeded_app):
        """The two-limits hazard this guarded is gone rather than fixed.

        The tab label's count came from ``glossary_repo().list(limit=500)`` while
        the panel was FETCHED on tab-open, so a client limit smaller than the
        server's silently shrank the number the tab had just promised. The terms
        are rendered server-side now, under one bound, so there is no second
        number to disagree and no fetch to keep in step."""
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        body = c.get("/semantic-layer?tab=all_glossary", headers=_auth(token)).text
        assert "/api/glossary?limit=" not in body
        from app.web.router import _GLOSSARY_COUNT_LIMIT

        assert _GLOSSARY_COUNT_LIMIT == 500


class TestCatalogSemanticsRBAC:
    """Metric visibility on this page must match `GET /api/metrics` — a
    metric whose table(s) the analyst can't access via their Data Package
    stack must not be server-rendered here either (#953 security fix)."""

    def _register_table(self, table_id: str, table_name: str | None = None):
        from src.repositories import table_registry_repo

        table_registry_repo().register(
            id=table_id,
            name=table_name or table_id,
            description="test table",
            source_type="keboola",
            query_mode="materialized",
        )

    def _grant(self, table_id: str, user_id: str = "analyst1"):
        from src.db import get_system_db
        from tests.conftest import grant_table_via_package

        conn = get_system_db()
        grant_table_via_package(conn, table_id, user_id)
        conn.close()

    def test_analyst_without_grant_does_not_see_metric_or_category(self, seeded_app):
        self._register_table("orders_tbl")
        _make_metric(
            id="finance/orders_total",
            name="orders_total",
            category="finance_only",
            table_name="orders_tbl",
        )
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        assert resp.status_code == 200
        body = resp.text
        assert "orders_total" not in body
        # The category has zero visible metrics — its header must not render.
        assert "finance_only" not in body

    def test_analyst_with_grant_sees_metric(self, seeded_app):
        self._register_table("orders_tbl2")
        self._grant("orders_tbl2")
        _make_metric(
            id="finance/orders_total2",
            name="orders_total2",
            category="finance_only2",
            table_name="orders_tbl2",
        )
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        assert resp.status_code == 200
        body = resp.text
        assert "orders_total2" in body
        assert "finance_only2" in body

    def test_admin_sees_metrics_regardless_of_stack(self, seeded_app):
        self._register_table("orders_tbl3")
        _make_metric(
            id="finance/orders_total3",
            name="orders_total3",
            category="finance_only3",
            table_name="orders_tbl3",
        )
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        assert resp.status_code == 200
        body = resp.text
        assert "orders_total3" in body


class TestCatalogSemanticsWayOut:
    """The projection is reached from the Library's Semantic models section, a
    chat citation or global search (the classic Catalog's card is retired, see
    the class above) — and is a nav destination in neither chrome, so without
    something lighting up the chrome reads as "nowhere".

    The standalone page answered that with its own `.sl-back` link out. Since
    the fold there is no standalone page to leave: the projection is a tab of
    the model list, and the tab strip beside it is the way to the rest of the
    surface. What survives from the original bug is the RAIL half — the
    Library item must still light up, or every semantic surface is a
    navigation blank spot."""

    def _body(self, seeded_app) -> str:
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        assert resp.status_code == 200
        return resp.text

    def test_rail_highlights_library_while_on_this_page(self, seeded_app, monkeypatch):
        monkeypatch.setenv("AGNES_UI_LAYOUT", "rail")
        body = self._body(seeded_app)
        # The Library rail item carries `on` — the same active class the rail
        # gives /library itself.
        assert 'class="rail-i on" href="/library" id="nav-artefacts"' in body


class TestCatalogSemanticsDetailRendering:
    """The expanded detail renders the full definition (description as
    sanitized markdown, a type/unit/grain meta line, and dimensions), and
    the row preview / filter index are plain-text projections (no literal
    markdown markup, synonyms searchable)."""

    def _page(self, seeded_app) -> str:
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/catalog/semantics", headers=_auth(token))
        assert resp.status_code == 200
        return resp.text

    def test_preview_is_plain_text_with_block_boundaries(self, seeded_app):
        import re

        _make_metric(
            description="## Heading Alpha\n\nFirst paragraph beta.",
        )
        body = self._page(seeded_app)
        m = re.search(r'<div class="sl-row__desc">([^<]*)</div>', body)
        assert m, "plain-text preview div missing"
        preview = m.group(1)
        assert "Heading Alpha" in preview
        assert "First paragraph beta." in preview
        # Adjacent blocks must not fuse into "AlphaFirst".
        assert "AlphaFirst" not in preview
        assert "#" not in preview

    def test_description_is_sanitized(self, seeded_app):
        _make_metric(
            description="[click](javascript:alert(1)) <script>alert(2)</script>",
        )
        body = self._page(seeded_app)
        assert 'href="javascript:' not in body
        assert "<script>alert(2)</script>" not in body

    def test_html_blob_description_does_not_leak_tags_into_the_preview(self, seeded_app):
        """A metric imported from OpenMetadata stores rich HTML in the same
        column a hand-authored one uses for markdown. Rendered as pure
        markdown, the blob was escaped into entities — leaving the tag-strip
        nothing to remove — and then unescaped back, so the analyst read the
        characters `<p><strong>` in the preview."""
        import re

        _make_metric(
            description="<p><strong>Live Deals</strong> - deals currently live.</p>",
            source="keboola_semantic_layer",
        )
        body = self._page(seeded_app)
        m = re.search(r'<div class="sl-row__desc">([^<]*)</div>', body)
        assert m, "plain-text preview div missing"
        preview = m.group(1)
        assert "Live Deals - deals currently live." in preview
        assert "&lt;" not in preview and "&gt;" not in preview

    def test_html_blob_description_renders_as_markup_in_the_detail(self, seeded_app):
        """Same input, other projection: the detail shows bold text rather
        than the literal characters of the tag."""
        _make_metric(
            description="<p><strong>Live Deals</strong> - deals currently live.</p>",
            source="keboola_semantic_layer",
        )
        body = self._page(seeded_app)
        assert "<strong>Live Deals</strong>" in body
        assert "&lt;strong&gt;" not in body

    def test_html_blob_description_is_still_sanitized(self, seeded_app):
        """Accepting HTML from the source widens what is displayed, never
        what is allowed — the nh3 allowlist is the same one."""
        _make_metric(
            description='<p onclick="steal()">hi</p><script>alert(3)</script>',
            source="keboola_semantic_layer",
        )
        body = self._page(seeded_app)
        assert "onclick" not in body
        assert "alert(3)" not in body

    def test_meta_line_shows_type_unit_grain_and_dimensions(self, seeded_app):
        _make_metric(
            type="ratio",
            unit="percentage",
            grain="session-week",
            dimensions=["Country", "Traffic Source"],
        )
        body = self._page(seeded_app)
        assert "ratio" in body
        assert "percentage" in body
        assert "session-week" in body
        assert "Country, Traffic Source" in body

    def test_filter_index_includes_synonyms(self, seeded_app):
        import re

        _make_metric(
            synonyms=["average order value", "AOV"],
        )
        body = self._page(seeded_app)
        m = re.search(r'data-ft="([^"]*)"', body)
        assert m, "filter index attribute (data-ft) missing"
        idx = m.group(1)
        assert "average order value" in idx
        assert "aov" in idx


class TestCatalogSemanticsSidebarLayout:
    """#1207 is now structurally impossible here, and this records why.

    A bare `nav { display: flex; … }` in style-custom.css was written for the
    header's primary nav but applied to every `<nav>` in the app, including
    this page's `.sl-cat-nav` — turning the category list into a horizontal row
    that `.sl-sidebar-body`'s `overflow: hidden` then clipped, so a populated
    semantic layer's sidebar rendered blank.

    The sidebar is gone: filtering moved to the shared toolbar, whose menu is a
    `<div role="menu">`. So rather than pin `display: block` on a class that no
    longer exists, this pins the reason the bug cannot return — the page owns
    no `<nav>` for that global rule to reach."""

    def test_the_page_owns_no_nav_for_the_global_rule_to_reach(self):
        from pathlib import Path

        tpl = Path("app/web/templates/semantic_layer_list.html").read_text(encoding="utf-8")
        assert "<nav" not in tpl, (
            "a <nav> here inherits the global `nav { display: flex }` (#1207) — "
            "the filter menu is a <div role='menu'>, which does not"
        )
        assert ".sl-cat-nav" not in tpl, "the sidebar's nav is retired, not merely unstyled"


def test_every_heading_the_allowlist_admits_is_styled_in_the_detail():
    """A preserved tag with no rule falls back to the browser default.

    The `html_source` allowlist keeps `h1`/`h5`/`h6` because dropping them
    fused the sections they separated. But `.sl-detail__desc` styled only
    `h2, h3`, so an imported `<h1>` rendered at ~2em with large margins inside
    a compact metric row — and out-shouted the page's own `<h1>Semantic
    layer</h1>` in the document outline. Preserving structure and sizing it
    are two halves of the same change.
    """
    from pathlib import Path

    import app.markdown_render as mr

    tpl = Path("app/web/templates/semantic_layer_list.html").read_text(encoding="utf-8")
    admitted = {
        t for t in (mr._ALLOWED_TAGS | mr._HTML_SOURCE_EXTRA_TAGS) if len(t) == 2 and t[0] == "h" and t[1].isdigit()
    }
    assert admitted, "expected the allowlists to admit heading tags"
    missing = [h for h in sorted(admitted) if f".sl-detail__desc {h}" not in tpl]
    assert not missing, (
        f"headings admitted by the allowlist but unstyled in .sl-detail__desc: {missing} — "
        "they will render at browser-default size inside a compact metric row"
    )


class TestCatalogSemanticsDetailCompleteness:
    """Every stored field of a metric definition reaches the detail.

    The four below were carried by `metric_definitions` and by the importer but
    never rendered, so the page showed a metric's *generated* SQL while hiding
    the upstream `expression` it was composed from — the field an analyst opens
    the detail to read.
    """

    def _page(self, seeded_app) -> str:
        c = seeded_app["client"]
        resp = c.get("/catalog/semantics", headers=_auth(seeded_app["analyst_token"]))
        assert resp.status_code == 200
        return resp.text

    def test_expression_is_shown(self, seeded_app):
        """The Keboola semantic-layer import stores it on every metric it
        writes (connectors/keboola/semantic_layer.py), and eleven of the
        bundled YAML metrics carry one."""
        _make_metric(expression="SUM(mrr_amount) / COUNT(DISTINCT account_id)")
        body = self._page(seeded_app)
        assert "SUM(mrr_amount) / COUNT(DISTINCT account_id)" in body

    def test_time_column_is_shown(self, seeded_app):
        _make_metric(time_column="billing_date")
        assert "billing_date" in self._page(seeded_app)

    def test_filters_are_shown(self, seeded_app):
        _make_metric(filters=["status = 'active'", "region IS NOT NULL"])
        body = self._page(seeded_app)
        assert "status = &#39;active&#39;" in body
        assert "region IS NOT NULL" in body

    def test_sql_variants_are_shown(self, seeded_app):
        """Stored as a dict of variant name -> SQL; each needs its own labelled
        block, not a dumped repr."""
        _make_metric(sql_variants={"quarter": "SELECT 1 AS quarterly", "region": "SELECT 2 AS by_region"})
        body = self._page(seeded_app)
        assert "quarter" in body and "SELECT 1 AS quarterly" in body
        assert "region" in body and "SELECT 2 AS by_region" in body
        assert "{&#39;quarter&#39;:" not in body, "rendered as a python repr rather than per-variant blocks"


def test_web_uploaded_metrics_are_a_distinct_writer(seeded_app):
    """`POST /api/admin/metrics/import` must not stamp the same `source` the
    CLI import uses: `agnes admin metrics import --prune` deletes rows in that
    scope which its directory no longer lists, and an uploaded metric is in no
    directory. Sharing the value made hand-uploaded metrics collateral."""
    import io

    c, token = seeded_app["client"], seeded_app["admin_token"]
    resp = c.post(
        "/api/admin/metrics/import",
        files={"file": ("m.yml", io.BytesIO(b"name: uploaded\ncategory: ops\nsql: SELECT 1\n"), "text/yaml")},
        headers=_auth(token),
    )
    assert resp.status_code == 200, resp.text

    from src.repositories import metric_repo

    row = metric_repo().get("ops/uploaded")
    assert row is not None
    assert row["source"] == "web_upload", "an upload must not claim to be the CLI's yaml_import"


#: The door itself, asserted as a LINK — the page's own CSS legitimately
#: names the path in a comment, so a bare substring check would pass on
#: styling alone and never notice a missing anchor.
_DOOR = 'href="/semantic-layer"'


class TestCatalogSemanticsDoorToTheDocument:
    """This page renders the FLAT projection (`metric_definitions` +
    `glossary_terms`); the stored Ossie document itself is browsed at
    `/semantic-layer`. Both were once titled "Semantic layer" (this page is
    now "Metrics & glossary", that one "Semantic models" — see
    tests/test_semantic_page_names_contract.py), and this is the more
    reachable of the two, so a model with datasets and relationships but no
    metrics rendered "No metrics registered yet" here with nothing pointing at
    the document — the page read as "there is no semantic layer" while there
    was one. `/library`'s Definitions block already offers the door on exactly
    this condition (`has_semantic_models`); the standalone page did not.

    Gated on the same `_can_read_model` tier as the browse pages, NOT on the
    projection's counts: a caller who can read no model must not be sent to an
    empty page.
    """

    def _seed_model(self, *, slug: str = "retail", status: str = "valid") -> dict:
        from src.repositories import semantic_model_repo

        return semantic_model_repo().upsert(
            id=f"manual/_/{slug}",
            slug=slug,
            name=slug,
            description="Retail domain: orders and customers.",
            document="# fixture",
            document_json={
                "semantic_model": [
                    {
                        "name": slug,
                        "datasets": [{"name": "orders", "source": "db.public.orders", "fields": []}],
                    }
                ]
            },
            spec_version="0.2.0.dev0",
            content_hash=f"hash-{slug}",
            source="manual",
            source_ref=None,
            status=status,
            validation_errors=None,
            validated_at=None,
        )

    def _body(self, seeded_app, token_key: str) -> str:
        resp = seeded_app["client"].get("/catalog/semantics", headers=_auth(seeded_app[token_key]))
        assert resp.status_code == 200
        return resp.text

    def test_empty_state_claims_no_document_when_there_is_none(self, seeded_app):
        """Since the fold the Models tab is structural — the strip links to it
        from every tab, and it renders its own honest empty panel, so the
        old "is the door offered at all" gate has nothing left to protect.
        What still needs protecting is the SENTENCE: the metrics tab may only
        say "but this instance has a semantic model" when this caller has
        one."""
        body = self._body(seeded_app, "admin_token")
        assert "No metrics registered yet" in body
        assert "but this instance has a semantic model" not in body

    def test_door_is_offered_when_a_readable_model_exists(self, seeded_app):
        self._seed_model()
        body = self._body(seeded_app, "admin_token")
        assert _DOOR in body

    def test_empty_state_names_the_document_instead_of_only_the_import_command(self, seeded_app):
        """The exact confusion this fixes: zero metrics is the DEFAULT state of
        a converted document (an upstream model may declare datasets and
        relationships and no aggregations at all), so the empty state must
        explain the split rather than imply nothing was imported."""
        self._seed_model()
        body = self._body(seeded_app, "admin_token")
        assert "No metrics registered yet" in body
        assert _DOOR in body
        assert "agnes admin metrics import docs/metrics/" in body, (
            "the import hint is still the right next step for an instance that "
            "wants metrics — the document link is added beside it, not instead of it"
        )

    def test_analyst_without_a_grant_is_not_told_a_document_awaits_them(self, seeded_app):
        """`_can_read_model` is not admin-only, but it is not open either: an
        analyst with neither a direct model grant nor a Data Package grant
        would find the Models tab empty, so the metrics tab must not promise
        them a document sitting next door."""
        self._seed_model()
        body = self._body(seeded_app, "analyst_token")
        assert "but this instance has a semantic model" not in body


class TestCatalogSemanticsDeepLinkIntoTheDocument:
    """Per-row door into the document browser (#1707, N4).

    The two views of one metric did not know about each other: this flat page
    listed a projected metric with no way to reach the object it came from,
    and the object page had no way back. A metric row that resolves to a
    document object now carries an "in the model" link; a metric this
    instance authored by hand or imported from YAML has no such object and
    must carry none — a link that 404s is worse than no link.

    The mapping is the projector's own id formula
    (`src/semantic/projection.py::projected_metric_id`), not a guess at
    parsing the stored id apart.
    """

    _SLUG = "retail"
    _LINK = 'href="/semantic-layer/retail/metric:revenue"'

    def _seed_model(self, *, slug: str | None = None, metric_name: str = "revenue") -> dict:
        from src.repositories import semantic_model_repo

        slug = slug or self._SLUG
        return semantic_model_repo().upsert(
            id=f"manual/_/{slug}",
            slug=slug,
            name=slug,
            description="Retail domain.",
            document="# fixture",
            document_json={
                "semantic_model": [
                    {
                        "name": slug,
                        "datasets": [{"name": "orders", "source": "db.public.orders", "fields": []}],
                        "metrics": [
                            {
                                "name": metric_name,
                                "description": "Total order revenue.",
                                "expression": {"dialects": [{"dialect": "duckdb", "expression": "SUM(amount)"}]},
                            }
                        ],
                    }
                ]
            },
            spec_version="0.2.0.dev0",
            content_hash=f"hash-{slug}",
            source="manual",
            source_ref=None,
            status="valid",
            validation_errors=None,
            validated_at=None,
        )

    def _body(self, seeded_app, token_key: str = "admin_token") -> str:
        resp = seeded_app["client"].get("/catalog/semantics", headers=_auth(seeded_app[token_key]))
        assert resp.status_code == 200
        return resp.text

    def test_document_owned_metric_row_links_to_its_object_page(self, seeded_app):
        self._seed_model()
        _make_metric(
            id="manual/_/retail/revenue",
            name="revenue",
            display_name="Revenue",
            category="retail",
            source="manual",
            source_ref=None,
        )
        assert self._LINK in self._body(seeded_app)

    def test_metric_with_no_document_object_gets_no_link(self, seeded_app):
        """A yaml_import metric is a registry row with no document behind it —
        it must render bare even on an instance that HAS a readable model."""
        self._seed_model()
        _make_metric(id="revenue/mrr", name="mrr", source="yaml_import")
        body = self._body(seeded_app)
        assert "Monthly Recurring Revenue" in body
        assert "/semantic-layer/retail/metric:" not in body

    def test_link_is_not_offered_to_a_caller_who_cannot_read_the_model(self, seeded_app):
        """Same `_can_read_model` tier as the browse pages: an analyst without
        a grant would 404 on the object page, so the row stays bare for them."""
        self._seed_model()
        _make_metric(
            id="manual/_/retail/revenue",
            name="revenue",
            display_name="Revenue",
            category="retail",
            source="manual",
            source_ref=None,
        )
        assert self._LINK not in self._body(seeded_app, "analyst_token")

    def test_the_readable_model_sweep_runs_once_per_request(self, seeded_app, monkeypatch):
        """The deep-link map and the page header's browse-link gate are two
        answers off ONE `_can_read_model` sweep.

        The check resolves a model's Data Packages per row, so a second sweep
        doubles this page's semantic-layer cost for an answer it already had —
        invisible in output, which is why it is asserted on the call count."""
        import app.api.semantic_models as semantic_models

        self._seed_model(slug="retail")
        self._seed_model(slug="finance")

        real = semantic_models._can_read_model
        seen: list[str] = []

        def counting(user, row, conn):
            seen.append(str(row.get("slug")))
            return real(user, row, conn)

        monkeypatch.setattr(semantic_models, "_can_read_model", counting)
        self._body(seeded_app)
        assert len(seen) == 2, f"expected one sweep over the two models, got {len(seen)} checks: {seen}"

    def test_the_back_links_q_value_matches_what_this_page_filters_on(self, seeded_app):
        """The round trip's data agreement, end to end.

        The object page PRODUCES `?q=<term>`; this page's filter CONSUMES it
        against each row's `data-ft` index (lowercased on both sides). Asserted
        as one dataflow rather than by grepping for the JS: a `q` the index
        does not contain lands the reader on an empty list, and neither half
        can see that on its own."""
        import re
        from urllib.parse import unquote

        self._seed_model()
        _make_metric(
            id="manual/_/retail/revenue",
            name="revenue",
            display_name="Revenue",
            category="retail",
            source="manual",
            source_ref=None,
        )
        c = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])

        obj = c.get("/api/semantic-models/retail/objects/metric:revenue", headers=headers)
        assert obj.status_code == 200, obj.text
        produced = re.fullmatch(r"/semantic-layer\?tab=all_metrics&q=(.*)", obj.json()["registry_href"] or "")
        assert produced, "the metric object page emitted no registry back link"
        term = unquote(produced.group(1)).lower()

        body = self._body(seeded_app)
        rows = re.findall(r'data-ft="([^"]*)"', body)
        assert any(term in row for row in rows), (
            f"no metric row indexes {term!r} — the back link would land on an empty filter"
        )
        # ...and the consumer end is wired at all: without this read the term
        # arrives in the URL and the list renders unfiltered.
        assert "URLSearchParams(window.location.search).get('q')" in body


class TestSemanticPagesAreWhiteSheets:
    """The semantic layer pages are white, like the app around
    them (#1898).

    Both are reached from the Library's Definitions block, and the Library — like
    every index page (`.idx`) and every admin page (`.container--full`) — paints
    its shell `--ds-surface`. A semantic page that extends a base which does
    not paint turned the canvas grey on the way in: two products, one journey.
    Each of the three now lands on a white sheet through the shell it is
    actually on — the index shell's own `.idx` rule, the shared
    `body.page-sheet` modifier, or the `body.detail-page` family on the same
    CSS rule — rather than by carrying a page background of its own, which is
    what the design-system contract forbids and what would drift the moment one
    of them was edited."""

    # One assertion per page, naming the mechanism that actually paints it —
    # the three pages sit on three different shells since the #1707 rebuild,
    # and asserting a single `page-sheet` opt-in across all three would pass
    # only by adding a redundant class to two pages that are already white.
    def test_every_semantic_page_lands_on_a_white_sheet(self):
        from pathlib import Path

        tpl = Path("app/web/templates")

        # The model list is on the index shell, whose `.idx` rule paints
        # --ds-surface for every index page (My Stack, Catalog, Library).
        lst = (tpl / "semantic_layer_list.html").read_text(encoding="utf-8")
        assert '{% extends "base_index.html" %}' in lst
        idx = Path("app/web/static/style-custom.css").read_text(encoding="utf-8")
        assert "background: var(--ds-surface)" in idx.split(".idx {", 1)[1].split("}", 1)[0], (
            "the index shell stopped painting its own surface — the model list "
            "would fall back onto the grey canvas with nothing to say so"
        )

        # The model detail page is on `base_page.html`, which paints nothing of
        # its own, so it is the one page that opts in by name.
        detail = (tpl / "semantic_layer_detail.html").read_text(encoding="utf-8")
        assert '{% extends "base_page.html" %}' in detail
        assert '{% block body_attrs %}class="page-sheet"{% endblock %}' in detail

    def test_the_modifier_paints_the_body_and_outranks_the_theme(self):
        """On the BODY, so it is full bleed — painting the padded `.container`
        would leave grey gutters beside a white column. And with the extra
        element in the selector, so it beats `[data-theme="paper"] body` (which
        is what paints the grey) without depending on sheet order."""
        from pathlib import Path

        css = Path("app/web/static/style-custom.css").read_text(encoding="utf-8")
        assert "html body.page-sheet,\nhtml body.detail-page { background: var(--ds-surface); }" in css, (
            "the sheet rule must paint both the opt-in class and the detail-page family"
        )
        paper = Path("app/web/static/css/paper-skin.css").read_text(encoding="utf-8")
        assert '[data-theme="paper"] body {' in paper, (
            "the rule this one has to outrank has moved — re-check the specificity note"
        )

    # The app-side detail pages, named rather than globbed: `*_detail.html` also
    # matches the admin ones (already white via `.container--full`) and the
    # semantic-layer document page (an opt-in above, since it is not on the
    # shared detail shell).
    DETAIL_FAMILY = (
        "marketplace_plugin_detail.html",
        "marketplace_item_detail.html",
        "data_app_detail.html",
        "library_detail.html",
        "library_file_detail.html",
        "memory_domain_detail.html",
    )

    def test_the_detail_page_family_is_on_the_same_rule(self):
        from pathlib import Path

        tpl = Path("app/web/templates")
        for name in self.DETAIL_FAMILY:
            text = (tpl / name).read_text(encoding="utf-8")
            assert 'class="detail-page"' in text, f"{name} lost the class that paints its sheet"


class TestGlossaryRowExpansion:
    """A term row opens only when opening shows something.

    A metric always has SQL behind it, so its expansion always pays. A term
    carries a definition and `see_also` and nothing else — so on the common
    row, expanding repeated the line above it verbatim, which teaches a reader
    to stop clicking.
    """

    def test_a_plain_short_term_is_not_marked_expandable(self, seeded_app):
        """Nothing behind it, so the page gives it no chevron and no click."""
        from src.repositories import glossary_repo

        glossary_repo().create(id="gl_bench", term="Bench", definition="Unassigned but available time.")
        body = (
            seeded_app["client"].get("/semantic-layer?tab=all_glossary", headers=_auth(seeded_app["admin_token"])).text
        )
        row = body.split('id="glossary-list"', 1)[1].split("</div>", 1)[0]
        assert "data-has-more" not in row

    def test_an_expansion_does_not_repeat_the_definition(self, seeded_app):
        """The bug this whole rule exists for, in its last hiding place.

        Flattening the plain rows left the expandable ones — and a row opened
        for its `see_also` still rendered the definition again above it, word
        for word, under a sentence the closed row had already shown in full.
        The panel carries the definition only when the markdown renders
        something the preview could not.
        """
        from src.repositories import glossary_repo

        glossary_repo().create(
            id="gl_credit",
            term="Credit note",
            definition="A reduction against an issued invoice.",
            see_also=["Net revenue"],
        )
        body = (
            seeded_app["client"].get("/semantic-layer?tab=all_glossary", headers=_auth(seeded_app["admin_token"])).text
        )
        detail = body.split('id="glossary-list"', 1)[1].split('<div class="sl-detail">', 1)[1]
        detail = detail.split("</div>\n        </div>", 1)[0]
        assert "sl-seealso" in detail, "the reference is what earned this row its chevron"
        assert "A reduction against an issued invoice." not in detail, (
            "the closed row already shows this sentence in full"
        )

    def test_a_long_plain_definition_is_still_not_expandable(self, seeded_app):
        """Length is not a reason, and this is the regression it replaces.

        A definition that overran the one-line clamp by a couple of words used
        to earn a chevron, and opening it showed the same sentence again. The
        row wraps to two lines instead, so the only thing length can now do is
        take a second line.
        """
        from src.repositories import glossary_repo

        glossary_repo().create(
            id="gl_long",
            term="Utilization",
            definition=(
                "The share of a delivery person's available hours that were booked to "
                "client work in the period, excluding internal projects and holiday."
            ),
        )
        body = (
            seeded_app["client"].get("/semantic-layer?tab=all_glossary", headers=_auth(seeded_app["admin_token"])).text
        )
        assert "data-has-more" not in body


class TestSemanticPageChrome:
    """The two semantic pages had drifted into looking like a different product
    from the Library one click away."""

    def test_the_semantic_back_link_matches_every_other_way_back(self):
        """It diverged from `.apg-back` on weight, spacing and hover colour —
        three near-misses that make one page feel like a different product."""
        from pathlib import Path

        for name in ("semantic_layer_list.html", "semantic_layer_detail.html"):
            css = Path("app/web/templates/%s" % name).read_text(encoding="utf-8")
            css = css.split(".slb-back {")[1].split("}")[0]
            assert "font-weight: 600" in css, name
            assert "margin: 0 0 10px" in css, name


class TestSemanticPageDetails:
    """Four near-misses that each made this corner read as a different product
    from the rest of the app."""

    def test_a_model_card_never_advertises_a_zero(self, seeded_app):
        """A zero spent one of the card's three visible chips saying a thing is
        absent, which pushed the real counts behind a "+2" and truncated the
        survivors mid-word ("0 constrai…")."""
        body = seeded_app["client"].get("/semantic-layer", headers=_auth(seeded_app["admin_token"])).text
        for noun in ("constraint", "relationship", "glossary term", "dataset", "metric"):
            assert "0 %s" % noun not in body


class TestOneToolbarOverThreeBuckets:
    """One filtering idiom for the whole app, and one for the whole page.

    This page carried three: Semantic models had none, Metrics had a left
    sidebar of categories plus its own search box, Glossary had a different
    sidebar plus another search box — while the Library, /chats and three admin
    pages all run on static/js/filter_toolbar.js. Then it carried three
    toolbars, one per tab, which was consistent but still meant a search saw
    only the tab it was typed on.

    Now: one toolbar over the page, the tabs UNDER it as buckets of what
    survives. Narrow above, and every tab's count moves.
    """

    def _body(self, seeded_app, tab=""):
        url = f"/semantic-layer?tab={tab}" if tab else "/semantic-layer"
        return seeded_app["client"].get(url, headers=_auth(seeded_app["admin_token"])).text

    def test_all_three_buckets_render_on_every_tab(self, seeded_app):
        """What makes one search able to see all three. The rows have to BE on
        the page; the tab only decides which block is shown."""
        _make_metric()
        _seed_model()
        from src.repositories import glossary_repo

        glossary_repo().create(id="gl_b", term="Bench", definition="Unassigned.")
        for tab in ("", "all_metrics", "all_glossary"):
            body = self._body(seeded_app, tab)
            for bucket in ("models", "all_metrics", "all_glossary"):
                assert f'data-bucket="{bucket}"' in body, (tab, bucket)
            assert 'data-tab="all_metrics"' in body, tab
            assert 'data-tab="all_glossary"' in body, tab

    def _facet_options(self, body: str) -> dict:
        """Every rendered option as ``{facet: {value: count}}``, read off the
        menu the page actually serves."""
        import re

        menu = body.split('id="sl-filter-menu"', 1)[1].split('id="sl-tabs"', 1)[0]
        out: dict = {}
        for m in re.finditer(
            r'data-facet="([^"]+)" value="([^"]*)">'
            r'<span class="fbar-menu__opt-text">([^<]*)</span>'
            r'<span class="fbar-menu__opt-n">(\d+)',
            menu,
        ):
            out.setdefault(m.group(1), {})[m.group(2)] = int(m.group(4))
        return out

    def _seed_two_documents(self) -> None:
        """Two documents that declare metrics, plus one hand-authored metric —
        the shape that makes the Model facet split three ways (two models and
        "Defined directly") with model CARDS on the page beside the rows."""
        from src.repositories import semantic_model_repo
        from src.semantic.projection import projected_metric_id

        for slug, metrics in (("retail", ("win_rate", "headcount")), ("finance_ops", ("utilization",))):
            doc = {"name": slug, "datasets": [], "metrics": [{"name": n} for n in metrics]}
            semantic_model_repo().upsert(
                id=f"manual/_/{slug}", slug=slug, name=slug, description="",
                document="# fixture", document_json={"semantic_model": [doc]},
                spec_version="0.2.0.dev0", content_hash=f"h-{slug}", source="manual",
                source_ref=None, status="valid", validation_errors=None, validated_at=None,
            )
            for n in metrics:
                _make_metric(id=projected_metric_id("manual", None, doc, n), name=n,
                             display_name=n, category=slug, sql="SELECT 1",
                             description=f"Projected from {slug}.")
        _make_metric(id="finance/dso", name="dso", display_name="dso", category="finance",
                     sql="SELECT 1", description="Hand-authored.")

    def test_a_model_card_declares_the_three_facet_axes(self, seeded_app):
        """The engine reads a MISSING facet attribute as the empty string and
        hides the row, so a card that declared none vanished the moment any
        facet was selected — including the Model option naming that very card's
        document. A model's value on the Model axis is itself."""
        self._seed_two_documents()
        body = self._body(seeded_app)
        card = body.split('data-tab="models" data-name="retail"', 1)[1].split(">", 1)[0]
        assert 'data-model="retail"' in card, (
            f"a model card is its OWN model, never {_direct_key()!r}: {card}"
        )
        assert 'data-source="manual"' in card, f"a model has a real source: {card}"
        assert 'data-domain=""' in card, f"a document has no business domain: {card}"

    def test_every_option_counts_the_rows_it_will_leave_on_screen(self, seeded_app):
        """`_flat_facet`'s whole contract: "an option's number is the number of
        rows clicking it leaves on screen". It was false for every Model and
        Source option while the model cards were tallied but unmatchable — the
        route counted each card into "Defined directly" and into no source at
        all, so the menu over-stated one slice by the number of models and
        under-stated the rest."""
        self._seed_two_documents()
        body = self._body(seeded_app)
        options = self._facet_options(body)
        assert options.get("model"), "the Model facet has to render for this to mean anything"
        for facet, attr in (("model", "data-model"), ("domain", "data-domain"), ("source", "data-source")):
            for value, stated in options.get(facet, {}).items():
                on_page = body.count(f'{attr}="{value}"')
                assert stated == on_page, (
                    f"{facet}={value!r} offers {stated} but {on_page} rows carry it"
                )

    def test_defined_directly_does_not_count_the_model_cards(self, seeded_app):
        """The visible face of the same bug: two documents and ONE
        hand-authored metric reported "Defined directly 3"."""
        self._seed_two_documents()
        options = self._facet_options(self._body(seeded_app))
        assert options["model"][_direct_key()] == 1, (
            "only the hand-authored metric is defined directly; the model cards are not"
        )
        assert options["model"]["retail"] == 3, "two projected metrics and the card itself"
        assert options["model"]["finance_ops"] == 2, "one projected metric and the card itself"

    def test_a_long_option_label_cannot_push_its_count_out_of_the_popover(self):
        """A facet value is DATA — a model slug is routinely a long underscored
        identifier with no break opportunity of its own, which ran out of the
        popover's fixed width and carried the count off the visible box with
        it. The count is the one thing an option has to state, so the label has
        to yield to it. Asserted on the stylesheet because nothing else on this
        page can see a number that is merely off-screen."""
        from pathlib import Path

        css = Path("app/web/static/css/filter_toolbar.css").read_text(encoding="utf-8")
        label = css.split(".fbar-menu__opt-text {", 1)[1].split("}", 1)[0]
        assert "min-width: 0" in label and "overflow-wrap: anywhere" in label, label
        count = css.split(".fbar-menu__opt-n {", 1)[1].split("}", 1)[0]
        assert "flex: none" in count, f"the count must not be squeezed to nothing: {count}"

    def test_the_toolbar_looks_like_the_one_it_claims_to_be(self, seeded_app):
        """This page ran the Library's filtering ENGINE and the Library's
        left-to-right ORDER while rendering the flat default treatment, so the
        two bars still read as different products: Filter was a 38px bordered
        box on `--ds-surface` next to the Library's 32px borderless utility,
        search was the row's only flex-grow child and therefore its loudest
        element, and the Filter glyph was a one-off nobody else drew.

        `.fbar--ranked` is the shared block /library and /chats opt into, and
        its own note is that it lives in the shared sheet precisely so a third
        page cannot drift. Asserted against the LIVE Library markup rather than
        a copied literal — a hard-coded path would let the two diverge again the
        next time the icon is redrawn."""
        from pathlib import Path

        import re

        #: The Filter control renders only when a facet has two values, so the
        #: bar has to have something to filter before this can look at it.
        self._seed_two_documents()
        body = self._body(seeded_app)

        bar = re.search(r'<div class="([^"]*\bsl-fbar\b[^"]*)"', body)
        assert bar, "the page's own toolbar element must be findable by its sl-fbar class"
        assert "fbar--ranked" in bar.group(1).split(), (
            f"the bar must opt into the ranked treatment its neighbours use: {bar.group(1)!r}"
        )

        #: The PATH, matched as such. Splitting on the first `d="` after the
        #: button silently lands on `aria-expanded="false"` and compares
        #: "false" with "false", which passes whatever either icon is drawn as.
        def glyph(markup: str, btn_id: str) -> str:
            after = markup.split(f'id="{btn_id}"', 1)[1]
            found = re.search(r'<path d="([^"]+)"', after)
            assert found, f"{btn_id} must draw a path: {after[:200]}"
            return found.group(1)

        library = Path("app/web/templates/library.html").read_text(encoding="utf-8")
        canonical = glyph(library.split("{% else %}", 1)[-1], "lib-filter-btn")
        ours = glyph(body, "sl-filter-btn")
        assert ours == canonical, f"one Filter glyph for the app: {ours!r} != {canonical!r}"
        assert ours.startswith("M4 5h16"), f"the funnel every other page draws: {ours!r}"

    def test_the_sort_dropdowns_own_assets_are_on_the_page(self, seeded_app):
        """Both are per-page, like /library's and /chats's, and missing either
        one fails silently in a way only a human eye catches: without the
        stylesheet the button's visually-hidden field name renders as visible
        text ("Sort definitions A → Z") and the chevron draws unsized; without
        the script the menu never opens at all."""
        body = self._body(seeded_app)
        assert "css/ds_dropdown.css" in body, "the component's stylesheet"
        assert "js/components/ds_dropdown.js" in body, "the component's script"


class TestSearchSpansTheTabs:
    """A search used to see only the tab it was typed on: asking for "margin"
    on Glossary found nothing while two metrics named "…margin" sat one tab
    away, and nothing on screen suggested looking.

    An earlier fix shipped each tab a text index of the other two. That is gone:
    with all three buckets on the page the rows themselves answer, the tab
    badges move as you type, and there is no second copy of the data to drift."""

    def _body(self, seeded_app, tab=""):
        url = f"/semantic-layer?tab={tab}" if tab else "/semantic-layer"
        return seeded_app["client"].get(url, headers=_auth(seeded_app["admin_token"])).text

    def test_a_model_card_carries_the_search_index(self, seeded_app):
        """The cards had no `data-ft`, so the box matched nothing and reported
        "0 of 2" for a model that was on screen."""
        _seed_model()
        body = self._body(seeded_app)
        # The ARTICLE, not the first mention of the class — the page's own
        # stylesheet talks about `.fbar-card` well above the markup.
        card = body.split('<article class="fbar-card"', 1)[1].split(">", 1)[0]
        assert "data-ft=" in card, card


class TestTheViewRidesTheUrl:
    """These tabs used to be real links, so the address named the tab you were
    on, Back returned to the previous one and a copied link opened where you
    were. Turning them into client-side buckets took all three away silently:
    you could click Glossary and hand someone a link that opened on Metrics."""

    def test_the_tab_and_query_are_written_back_to_the_url(self):
        from pathlib import Path

        tpl = Path("app/web/templates/semantic_layer_list.html").read_text(encoding="utf-8")
        fn = tpl.split("function syncUrl()", 1)[1].split("\n    }", 1)[0]
        assert "history.pushState" in fn and "history.replaceState" in fn, (
            "push for the tab, replace for the query"
        )
        assert "if (tab !== 'models') p.set('tab', tab)" in fn, (
            "the default tab keeps the bare URL — one canonical address"
        )
        assert "if (q) p.set('q', q)" in fn


class TestEveryRowDeclaresItsBucket:
    """The bug this pins, which was invisible in the count and obvious on
    screen: the model cards carried no `data-tab`, so the engine hid them the
    moment another segment was chosen and never brought them back — while the
    tab badge, which defaulted a missing attribute to `models`, cheerfully
    reported "2" over an empty grid. Switch to All metrics, switch back, and
    the page said there were two models while showing none.
    """

    def test_a_model_card_declares_its_bucket(self, seeded_app):
        _seed_model()
        body = seeded_app["client"].get(
            "/semantic-layer", headers=_auth(seeded_app["admin_token"])
        ).text
        card = body.split('<article class="fbar-card"', 1)[1].split(">", 1)[0]
        assert 'data-tab="models"' in card, card
        # Real quotes, not `&#34;`. `escape` returns Markup and Jinja's `~`
        # escapes the plain side when either operand is Markup, so building this
        # attribute string with `| e` mangled its own quotes and the browser
        # read the value as a stray attribute — which still matched most
        # searches, which is how it survived a screenshot.
        assert "&#34;" not in card, card

    def test_the_count_does_not_default_a_missing_bucket(self):
        """The fallback is what made the failure silent. A row that declares no
        bucket must be counted nowhere — which is visible — rather than
        counted somewhere the engine will not show it."""
        from pathlib import Path

        tpl = Path("app/web/templates/semantic_layer_list.html").read_text(encoding="utf-8")
        fn = tpl.split("function refreshTabCounts()", 1)[1].split("\n    }", 1)[0]
        assert "|| 'models'" not in fn
        assert "if (!tab) return;" in fn


class TestTheToolbarsRemainingControls:
    """Three things a reader expected the toolbar to do and it did not."""

    def test_a_deep_linked_query_survives_the_first_paint(self):
        """It did not: `syncUrl()` ran on the engine's first apply() with an
        empty box and replaceState'd `q` straight out of the address, so the
        read at the end of the file found nothing. Reloading a filtered link
        gave the whole list with the query sitting in the box, describing a
        filter that was not applied."""
        from pathlib import Path

        tpl = Path("app/web/templates/semantic_layer_list.html").read_text(encoding="utf-8")
        read_at = tpl.index("const INITIAL_Q")
        writes_at = tpl.index("function syncUrl()")
        assert read_at < writes_at, "the query must be read before anything can rewrite the URL"
        assert "box.value = INITIAL_Q" in tpl

    def test_clear_all_clears_the_search_too(self):
        """It cleared the FACETS and left the box holding a query the reader had
        just asked to be rid of — so the list stayed narrowed and the button
        looked broken. Delegated, because the engine rebuilds that button."""
        from pathlib import Path

        tpl = Path("app/web/templates/semantic_layer_list.html").read_text(encoding="utf-8")
        assert "e.target.closest('.fbar-chips__clear')" in tpl
        blk = tpl.split("e.target.closest('.fbar-chips__clear')", 1)[1].split("});", 1)[0]
        assert "box.value = ''" in blk

    def test_a_model_card_states_all_of_its_counts(self, seeded_app):
        """Three chips at 11ch each turned five counts into "2 datasets ·
        2 metrics · 2 constrai…" plus a "+2". Counts are prose and belong in
        the meta line; the dialect is a label and belongs in the chip."""
        # A model with actual objects: the local `_seed_model` declares an
        # empty `datasets` list, so every count is zero and the meta line is
        # correctly empty — which would pass this test for the wrong reason.
        _seed_model(datasets=[{"name": "orders", "source": "db.public.orders"}])
        body = seeded_app["client"].get(
            "/semantic-layer", headers=_auth(seeded_app["admin_token"])
        ).text
        assert "fbar-card__tag--more" not in body, "no counts hidden behind a +N"
        meta = body.split('class="fbar-card__meta"', 1)[1].split("</p>", 1)[0]
        assert "dataset" in meta, meta
