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

import pytest

from tests.metric_governance_helpers import enable_metric_governance


@pytest.fixture(autouse=True)
def _metric_governance_on(e2e_env, monkeypatch):
    enable_metric_governance(monkeypatch)


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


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

    def test_the_object_page_back_link_points_at_the_metric_catalog(self, seeded_app):
        from src.metric_urls import metric_path

        self._seed_model()
        _make_metric(
            id="manual/_/retail/revenue",
            name="revenue",
            display_name="Revenue",
            category="retail",
            source="manual",
            source_ref=None,
        )
        obj = seeded_app["client"].get(
            "/api/semantic-models/retail/objects/metric:revenue", headers=_auth(seeded_app["admin_token"])
        )
        assert obj.status_code == 200, obj.text
        assert obj.json()["registry_href"] == metric_path("manual/_/retail/revenue")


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
