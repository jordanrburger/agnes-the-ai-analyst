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
import re
from pathlib import Path
from urllib.parse import quote

import pytest

from src.db import get_system_db

_SLUG = "retail"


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


class TestModelList:
    def test_the_list_offers_a_way_back(self, seeded_app):
        """It was a dead end (#1898).

        The page is reached from the Library's Definitions block and from
        /catalog/semantics; the rail has no Semantic-layer row (/library is its
        one browse surface) and the page carried no back link, so the only route
        out was the browser's Back button. It returns to the Definitions block
        rather than to the top of the Library — the same `semantics` key
        /catalog/semantics resolves, so the two pages leave by the same door."""
        _seed_model()
        c = seeded_app["client"]
        r = c.get("/semantic-layer", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert '<a class="slb-back" href="/library#lib-defs">' in r.text
        assert "Library" in r.text.split('class="slb-back"', 1)[1].split("</a>", 1)[0]

    def test_list_shows_counts_and_source_badge(self, seeded_app):
        _seed_model(source="manual")
        c = seeded_app["client"]
        r = c.get("/semantic-layer", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        body = r.text
        assert "retail" in body
        # Object counts per type — 2 datasets, 1 metric, 1 constraint,
        # 1 relationship, 1 glossary term — in the card's META line, not its
        # `tags` slot. The slot shows three chips at 11ch each, so five counts
        # came out as "2 datasets · 2 metrics · 2 constrai…" with the rest
        # behind a "+2": counts are prose, and the SQL dialect (one short
        # label) is what belongs in a chip.
        meta = body.split('class="fbar-card__meta"', 1)[1].split("</p>", 1)[0]
        for expect in ("2 datasets", "1 metric", "1 constraint", "1 relationship", "1 glossary term"):
            assert expect in meta, (expect, meta)
        assert "fbar-card__tag--more" not in body, "nothing hidden behind a +N any more"
        # Native (source='manual') carries no "Imported from" badge.
        assert "Imported from" not in body

    def test_imported_model_carries_the_source_badge(self, seeded_app):
        _seed_model(id="manual/_/kb", slug="kb_retail", source="keboola_metastore")
        c = seeded_app["client"]
        r = c.get("/semantic-layer", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "Imported from Keboola" in r.text

    def test_a_model_with_no_source_is_native_on_the_list_too(self, seeded_app):
        """`is_imported` treats a falsy source as NATIVE (`(source or "manual")
        != "manual"`) and the detail/object pages route the badge through it.
        The list card compared `m.source != 'manual'` directly, so an empty
        source read as imported and `source_label(None)` rendered "Native" —
        the same row said "Imported from Native" on the list and plain "Native"
        on its own page."""
        _seed_model(id="manual/_/nosrc", slug="nosrc_retail", source="")
        c = seeded_app["client"]
        r = c.get("/semantic-layer", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200, r.text
        assert "nosrc_retail" in r.text
        assert "Imported from" not in r.text, "a model with no source is badged as imported"
        # ...and the detail page it contradicted still agrees.
        d = c.get("/semantic-layer/nosrc_retail", headers=_auth(seeded_app["admin_token"]))
        assert d.status_code == 200, d.text
        assert "Imported from" not in d.text

    def test_invalid_model_renders_stored_errors_not_silently(self, seeded_app):
        _seed_model(
            id="manual/_/broken",
            slug="broken_model",
            status="invalid",
            validation_errors=["datasets: this document has no datasets"],
        )
        c = seeded_app["client"]
        r = c.get("/semantic-layer", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "broken_model" in r.text
        assert "Invalid" in r.text
        assert "this document has no datasets" in r.text

    def test_non_admin_without_a_grant_does_not_see_the_model(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get("/semantic-layer", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200
        assert "retail" not in r.text

    def test_empty_list_offers_a_creation_cta_only_to_an_admin(self, seeded_app):
        """A3 follow-up (issue #1707): the empty-list panel's primary CTA must
        be a path that can actually succeed (spec §3, "never a CTA that
        can't succeed") — only an admin can act on "no semantic model
        available" (import/register a source), so only an admin gets the
        primary CTA; anyone else gets the neutral ask-an-admin copy and the
        `All metrics` cross-link stays a plain body link either way, never
        the CTA itself (it can just as easily be empty). Since the fold
        (#1707 N5) that cross-link is a TAB of this same page rather than a
        separate one, but its role in the empty state is unchanged."""
        c = seeded_app["client"]
        admin_r = c.get("/semantic-layer", headers=_auth(seeded_app["admin_token"]))
        assert admin_r.status_code == 200
        assert 'href="/admin/semantic-sources"' in admin_r.text
        assert "Add a semantic source" in admin_r.text
        assert 'href="/semantic-layer?tab=all_metrics"' in admin_r.text

        # A non-admin with nothing readable sees the same empty panel, but
        # the primary CTA (an admin-only action) is absent.
        no_grant_r = c.get("/semantic-layer", headers=_auth(seeded_app["analyst_token"]))
        assert no_grant_r.status_code == 200
        assert 'href="/admin/semantic-sources"' not in no_grant_r.text
        assert "Add a semantic source" not in no_grant_r.text
        assert 'href="/semantic-layer?tab=all_metrics"' in no_grant_r.text

    def test_non_admin_with_a_direct_grant_sees_the_model(self, seeded_app):
        row = _seed_model()
        _grant_model(row["id"])
        c = seeded_app["client"]
        r = c.get("/semantic-layer", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200
        assert "retail" in r.text

    def test_same_slug_rows_collapse_to_one_reachable_card(self, seeded_app):
        """Devin #1398: two models can share a slug (unique only per source).
        The list shows one card per slug — the newest readable row, the one the
        drill-down resolves to — never a second card that silently opens the
        first."""
        doc_a = {"semantic_model": [{"name": "older", "datasets": [{"name": "alpha_ds", "fields": []}]}]}
        doc_b = {"semantic_model": [{"name": "newer", "datasets": [{"name": "beta_ds", "fields": []}]}]}
        _seed_document("dup", doc_a, source="manual")
        _seed_document("dup", doc_b, source="ossie_git")  # coexists (different source), newer
        c = seeded_app["client"]
        r = c.get("/semantic-layer", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert r.text.count('href="/semantic-layer/dup"') == 1  # exactly one card for the slug
        d = c.get("/semantic-layer/dup", headers=_auth(seeded_app["admin_token"]))
        assert d.status_code == 200  # and it is reachable
        assert "beta_ds" in d.text  # opens the newer row, matching the single card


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

    def test_source_ref_filters_to_the_matching_models_only(self, seeded_app):
        _seed_model(id="manual/_/a", slug="alpha", source="ossie_git", source_ref="src-a")
        _seed_model(id="manual/_/b", slug="beta", source="ossie_git", source_ref="src-b")
        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models&source_ref=src-a", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "alpha" in r.text
        assert "beta" not in r.text

    def test_rbac_still_applies_underneath_the_source_ref_filter(self, seeded_app):
        """A non-admin caller who cannot read a model must not see it even
        when it matches the requested `source_ref`."""
        row = _seed_model(id="manual/_/a", slug="alpha", source="ossie_git", source_ref="src-a")
        _seed_model(id="manual/_/c", slug="charlie", source="ossie_git", source_ref="src-a")
        _grant_model(row["id"])  # analyst can read "alpha" only, not "charlie"
        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models&source_ref=src-a", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200
        assert "alpha" in r.text
        assert "charlie" not in r.text

    def test_unknown_source_ref_renders_the_empty_state_not_an_error(self, seeded_app):
        _seed_model(id="manual/_/a", slug="alpha", source="ossie_git", source_ref="src-a")
        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models&source_ref=does-not-exist", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "alpha" not in r.text

    def test_banner_shows_resolved_source_name(self, seeded_app):
        self._seed_source("src-a", name="Analytics git repo")
        _seed_model(id="manual/_/a", slug="alpha", source="ossie_git", source_ref="src-a")
        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models&source_ref=src-a", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "Analytics git repo" in r.text
        assert 'href="/semantic-layer?tab=models"' in r.text

    def test_banner_falls_back_to_the_raw_source_ref_when_unresolvable(self, seeded_app):
        _seed_model(id="manual/_/a", slug="alpha", source="ossie_git", source_ref="legacy-ref-123")
        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models&source_ref=legacy-ref-123", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "legacy-ref-123" in r.text

    def test_no_banner_when_source_ref_is_absent(self, seeded_app):
        _seed_model(id="manual/_/a", slug="alpha", source="ossie_git", source_ref="src-a")
        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "Showing models from" not in r.text

    def test_the_filtered_cards_link_pins_the_exact_row(self, seeded_app):
        """Devin review, #2534: the slug-only detail route
        (`_readable_model_for_link`) resolves to the NEWEST readable row
        sharing a slug, which is right for the unfiltered list and wrong
        once `source_ref` has chosen an OLDER row to show as the card —
        without a pin, source A's own card would silently open source B's
        newer same-slug document."""
        older = _seed_model(id="manual/_/older", slug="dup", source="ossie_git", source_ref="src-a")
        _seed_model(id="manual/_/newer", slug="dup", source="ossie_upload", source_ref="src-b")
        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models&source_ref=src-a", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert f"/semantic-layer/dup?model_id={quote(older['id'])}" in r.text

    def test_the_unfiltered_list_does_not_pin_model_id(self, seeded_app):
        """The pin is additive to the `source_ref` case — the ordinary
        browse link must not grow a query param nothing asked for."""
        _seed_model(id="manual/_/a", slug="alpha", source="ossie_git", source_ref="src-a")
        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert 'href="/semantic-layer/alpha"' in r.text

    def test_the_admin_links_own_source_id_still_resolves_a_null_ref_source(self, seeded_app, monkeypatch):
        """Devin review, #2534: the legacy Keboola env-credential path can
        resolve a source's OWN provenance to a `None` source_ref
        (`src/semantic/transports.py::resolve_provenance`) — a value no
        request can encode as a literal query string match. The admin link
        always sends the configured source's own id, so when that id
        matches no row's `source_ref` directly, the route must resolve it
        the same way `owned_model_counts` does and match the RESOLVED
        `(source, source_ref)` pair, `None` included — not silently render
        the empty state for a source whose own count is positive."""
        self._seed_source("ss-legacy", name="Legacy Keboola project")
        _seed_model(id="manual/_/a", slug="alpha", source="keboola_metastore", source_ref=None)

        from src.semantic import transports

        monkeypatch.setattr(transports, "resolve_provenance", lambda src: ("keboola_metastore", None))

        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models&source_ref=ss-legacy", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "alpha" in r.text
        assert "Legacy Keboola project" in r.text

    def test_a_shared_ref_under_a_different_source_label_is_not_included(self, seeded_app, monkeypatch):
        """Devin review, #2534: ownership is the FULL `(source, source_ref)`
        pair (`counts_by_provenance`), never `source_ref` alone. A migrated
        source's own resolved ref can be an arbitrary value (a connection
        id, say) that a different adapter is free to also use under its OWN
        label — a ref-only match would then fold that unrelated model into
        this source's filtered list, showing more cards than the count on
        `/admin/semantic-sources` that produced the link."""
        self._seed_source("ss-legacy", name="Legacy Keboola project")
        _seed_model(id="manual/_/keeper", slug="keeper", source="keboola_metastore", source_ref="conn-1")
        _seed_model(id="manual/_/outsider", slug="outsider", source="ossie_connection", source_ref="conn-1")

        from src.semantic import transports

        monkeypatch.setattr(transports, "resolve_provenance", lambda src: ("keboola_metastore", "conn-1"))

        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models&source_ref=ss-legacy", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "keeper" in r.text
        assert "outsider" not in r.text

    def test_the_filter_survives_the_clients_own_url_rewrite(self, seeded_app):
        """Devin review, #2534: the shared filter engine's first `apply()`
        rebuilds the address bar from scratch (`syncUrl()`), and it knew
        nothing about `source_ref` — so the very first render replaced the
        URL WITHOUT it, even though the rendered rows stayed filtered. A
        reload or a copied link then silently opened every model. `syncUrl`
        must re-set `source_ref` from the value the page loaded with, the
        same way it already does for `q` (`INITIAL_Q`)."""
        _seed_model(id="manual/_/a", slug="alpha", source="ossie_git", source_ref="src-a")
        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models&source_ref=src-a", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "INITIAL_SOURCE_REF" in r.text
        assert "p.set('source_ref', INITIAL_SOURCE_REF)" in r.text

    def test_a_duplicate_slug_from_another_source_does_not_hide_the_requested_row(self, seeded_app):
        """Devin review, #2534: a slug is unique only per ``(source,
        source_ref)``, so two different sources can own a same-slug model.
        Deduping to one row per slug BEFORE applying the filter let a NEWER
        row from another source win the slug and then get discarded by the
        filter — hiding the requested source's own (older) row even though
        its own count on `/admin/semantic-sources` says it owns one. The
        filter must run before the dedupe, not after."""
        older = _seed_model(id="manual/_/older", slug="dup", source="ossie_git", source_ref="src-a")
        _seed_model(id="manual/_/newer", slug="dup", source="ossie_upload", source_ref="src-b")
        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=models&source_ref=src-a", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        # Pinned by `model_id` (see `test_the_filtered_cards_link_pins_the_exact_row`
        # below) — the bare slug link would resolve to source B's newer row.
        assert f"/semantic-layer/dup?model_id={quote(older['id'])}" in r.text, (
            "source A's own row must still render a card"
        )

    def test_source_ref_filter_does_not_starve_other_sources_glossary_attribution(self, seeded_app):
        """Devin review, #2534: narrowing the Models tab to one source must
        not narrow `DeclaringModels` too. A term declared by a model from a
        DIFFERENT (filtered-out) source must still resolve to that model on
        the All-glossary tab, not fall back to "Defined directly" — the two
        registries render together on this page regardless of which tab is
        active, so a half-populated declaring-index corrupts a tab the
        `source_ref` filter was never meant to touch."""
        from src.repositories import glossary_repo, semantic_model_repo

        # Only model-a's document declares "ARR" (the shared `_document_json`
        # fixture's own custom_extensions glossary). model-b is seeded with a
        # bare document that declares nothing, so any attribution of "ARR" to
        # it (or to neither) would be this bug, not a coincidence of the
        # shared fixture content.
        _seed_model(id="manual/_/model-a", slug="model-a", source="ossie_git", source_ref="src-a")
        semantic_model_repo().upsert(
            id="manual/_/model-b",
            slug="model-b",
            name="model-b",
            description=None,
            document="# fixture, not schema-authored",
            document_json={"semantic_model": [{"name": "model-b", "datasets": []}]},
            spec_version="0.2.0.dev0",
            content_hash="hash-model-b",
            source="ossie_upload",
            source_ref="src-b",
            status="valid",
            validation_errors=None,
            validated_at=None,
        )
        glossary_repo().create(id="g1", term="ARR", definition="Annual recurring revenue.", source="manual")

        c = seeded_app["client"]
        r = c.get("/semantic-layer?tab=all_glossary&source_ref=src-b", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert 'class="sl-row__prov">model-a<' in r.text
        assert "Defined directly" not in r.text


class TestAModelIdPinsWhichSameSlugRowOpens:
    """Devin on #2467: a link that names ONE row cannot be built from its slug
    alone. `_readable_model_by_slug` resolves to the newest same-slug row the
    caller can read, which is right for a card in a list they were just shown
    and wrong for the Health tab's orphaned/invalid findings — those name a
    specific model and carry its `model_id` on the wire for that reason.

    `?model_id=` pins the row. Unlike the class above, these assert on where
    the request actually LANDS, not on the shell's JavaScript.
    """

    def _two_same_slug_rows(self):
        doc_a = {"semantic_model": [{"name": "older", "datasets": [{"name": "alpha_ds", "fields": []}]}]}
        doc_b = {"semantic_model": [{"name": "newer", "datasets": [{"name": "beta_ds", "fields": []}]}]}
        older = _seed_document("dup", doc_a, source="manual")
        newer = _seed_document("dup", doc_b, source="ossie_git")
        return older, newer

    def test_the_older_row_is_reachable_by_its_id(self, seeded_app):
        """Without the pin this URL serves `beta_ds` — the other model."""
        older, _ = self._two_same_slug_rows()
        r = seeded_app["client"].get(
            f"/semantic-layer/dup?model_id={older['id']}", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200
        assert "alpha_ds" in r.text
        assert "beta_ds" not in r.text

    def test_no_model_id_keeps_the_newest_row(self, seeded_app):
        """The browse behaviour every other link on the page relies on is
        unchanged — the pin is additive, not a new default."""
        self._two_same_slug_rows()
        r = seeded_app["client"].get("/semantic-layer/dup", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "beta_ds" in r.text

    def test_the_tab_strip_carries_the_pin(self, seeded_app):
        """A pinned page whose own tabs drop the pin loses the row on the
        first click."""
        older, _ = self._two_same_slug_rows()
        r = seeded_app["client"].get(
            f"/semantic-layer/dup?model_id={older['id']}", headers=_auth(seeded_app["admin_token"])
        )
        assert f"model_id={quote(older['id'])}" in r.text

    def test_an_id_whose_slug_does_not_match_the_path_is_not_served(self, seeded_app):
        """The id may only ever pin a row the URL already names — never reach
        sideways into a different model."""
        self._two_same_slug_rows()
        other = _seed_document("elsewhere", {"semantic_model": [{"name": "x", "datasets": []}]}, source="manual")
        r = seeded_app["client"].get(
            f"/semantic-layer/dup?model_id={other['id']}", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 404

    def test_an_unknown_id_is_a_404_not_a_fall_back_to_the_slug(self, seeded_app):
        """A finding's row deleted since the report was rendered must say so.
        Falling back would serve a DIFFERENT model under the name of the one
        that was asked for — the defect this pin exists to close."""
        self._two_same_slug_rows()
        r = seeded_app["client"].get(
            "/semantic-layer/dup?model_id=manual/_/no-such-row", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 404

    def test_the_pin_does_not_bypass_read_access(self, seeded_app):
        """`_can_read_model` still decides. A caller with no grant gets the
        same 404 the slug path gives them, id or no id."""
        older, _ = self._two_same_slug_rows()
        r = seeded_app["client"].get(
            f"/semantic-layer/dup?model_id={older['id']}", headers=_auth(seeded_app["analyst_token"])
        )
        assert r.status_code == 404

    def test_the_detach_toolbar_targets_the_pinned_row_not_the_newest(self, seeded_app):
        """Devin follow-up on #2467: the detach/re-attach buttons POST
        `/api/admin/semantic-models/{model_ref}/detach|reattach`, and
        `_resolve_model` accepts either an id or a slug. Before this, the
        toolbar always built that URL from the bare slug — on a pinned,
        duplicate-slug page the confirmation and toolbar state described
        the OLDER row on screen while the POST would have resolved (via
        slug) to the NEWER row instead, detaching a model the admin never
        looked at. The page must instead carry the exact resolved row's id
        into the toolbar's data attribute, so the client-side JS can target
        it directly."""
        older, _ = self._two_same_slug_rows()
        r = seeded_app["client"].get(
            f"/semantic-layer/dup?model_id={older['id']}", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200
        assert f'data-model-id="{older["id"]}"' in r.text

    def test_the_unpinned_toolbar_still_targets_the_row_actually_shown(self, seeded_app):
        """No `?model_id=` on the URL — `_readable_model_by_slug` resolves
        the newest same-slug row and the page renders IT. The toolbar's id
        must match that row (`newer`), not be left blank: a mutation always
        targets whatever the page is actually displaying, pinned or not."""
        _, newer = self._two_same_slug_rows()
        r = seeded_app["client"].get("/semantic-layer/dup", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert f'data-model-id="{newer["id"]}"' in r.text

    def test_the_detail_pages_object_links_carry_the_pin(self, seeded_app):
        """Devin review, #2534 follow-on: pinning the model detail page to
        the OLDER row is not enough on its own — every object link ON that
        page was still built from the bare slug, so clicking through to a
        dataset/metric/etc. fell back to `_readable_model_by_slug` (the
        NEWEST row) regardless of which row the page pinned and rendered."""
        older, _ = self._two_same_slug_rows()
        r = seeded_app["client"].get(
            f"/semantic-layer/dup?model_id={older['id']}", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200
        assert f"/semantic-layer/dup/dataset:alpha_ds?model_id={quote(older['id'])}" in r.text

    def test_the_unpinned_detail_pages_object_links_carry_no_pin(self, seeded_app):
        """The pin is additive, not invented: a page reached with no
        `model_id` builds plain object links, same as before this fix —
        only a caller-supplied pin is threaded forward, never conjured from
        the row `_readable_model_by_slug` happened to resolve."""
        self._two_same_slug_rows()
        r = seeded_app["client"].get("/semantic-layer/dup", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert 'href="/semantic-layer/dup/dataset:beta_ds"' in r.text

    def test_the_object_route_honors_a_model_id_pin(self, seeded_app):
        """Level 3 (Devin review, #2534 follow-on): without a pin, the object
        route resolved by slug alone (`_readable_model_by_slug`), always the
        NEWEST row — so a link built from an older pinned model page still
        opened the wrong document. It now resolves through the same
        `_readable_model_for_link` the level-2 page already uses."""
        older, _ = self._two_same_slug_rows()
        r = seeded_app["client"].get(
            f"/semantic-layer/dup/dataset:alpha_ds?model_id={older['id']}", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200
        assert "alpha_ds" in r.text

    def test_the_object_route_rejects_a_mismatched_model_id(self, seeded_app):
        """Same rule as the level-2 page: an id whose slug does not match
        the path is a 404, never a silent fall-back to the slug."""
        self._two_same_slug_rows()
        other = _seed_document("elsewhere", {"semantic_model": [{"name": "x", "datasets": []}]}, source="manual")
        r = seeded_app["client"].get(
            f"/semantic-layer/dup/dataset:alpha_ds?model_id={other['id']}", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 404

    def test_the_object_pages_own_links_carry_the_pin(self, seeded_app):
        """The object page's own links (the hero's back link, in this case)
        must keep naming the pinned row too, or a reader who arrived pinned
        loses the pin on the very next click."""
        older, _ = self._two_same_slug_rows()
        r = seeded_app["client"].get(
            f"/semantic-layer/dup/dataset:alpha_ds?model_id={older['id']}", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200
        assert f"model_id={quote(older['id'])}" in r.text


class TestModelDetail:
    def test_each_tab_renders(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        for tab, needle in [
            ("datasets", "orders"),
            ("metrics", "revenue"),
            ("constraints", "region_filter_required"),
            ("relationships", "orders_to_customers"),
            ("glossary", "ARR"),
        ]:
            r = c.get(f"/semantic-layer/{_SLUG}?tab={tab}", headers=_auth(seeded_app["admin_token"]))
            assert r.status_code == 200, tab
            assert needle in r.text, f"tab={tab} did not render {needle!r}"

    def test_constraints_severity_header_uses_fast_tooltip_not_title(self, seeded_app):
        """A7 (issue #1707): the 257-char severity explanation lived in a
        native `title=` on `<th>Severity</th>` — a 600ms+ OS-controlled show
        delay, no styling, and prone to clipping in a scrollable ancestor.
        Converted to the shared `[data-tip]` fast-tooltip (components.css)
        with `aria-label` carrying the same text (the repo convention —
        `title` is never used alongside `data-tip`) and a short one-sentence
        summary; the fuller nuance moved to a note under the table. No
        `role="note"` on the `<th>` — that would override its implicit
        `columnheader` role and break screen-reader table navigation."""
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}?tab=constraints", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        body = r.text
        th_match = re.search(r"<th[^>]*>Severity</th>", body)
        assert th_match, "Severity <th> not found"
        th_tag = th_match.group(0)
        assert "title=" not in th_tag
        assert 'role="note"' not in th_tag, "role=note would override the <th>'s implicit columnheader role"
        tip_match = re.search(r'data-tip="([^"]+)"', th_tag)
        assert tip_match, "Severity <th> is missing data-tip"
        tip_text = tip_match.group(1)
        assert len(tip_text) < 160
        # Soft-enforce: an error never blocks a query, only flips the
        # validate-query verdict — the copy must not claim otherwise.
        assert "enforcement is soft" in tip_text
        aria_match = re.search(r'aria-label="([^"]+)"', th_tag)
        assert aria_match, "Severity <th> is missing aria-label"
        assert aria_match.group(1) == tip_text
        # The fuller nuance (which constraint types are checkable today) now
        # lives in a short note under the table, not squeezed into the tooltip.
        assert "statically checkable today" in body

    def test_default_tab_is_datasets(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "orders" in r.text

    def test_unknown_slug_is_404(self, seeded_app):
        c = seeded_app["client"]
        r = c.get("/semantic-layer/does-not-exist", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 404

    def test_non_admin_without_a_grant_gets_404(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 404

    def test_cross_link_from_dataset_row_to_metrics_tab(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}?tab=datasets", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "tab=metrics&amp;q=orders" in r.text

    def test_q_prefilters_the_active_tab(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}?tab=datasets&q=customers", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "customers" in r.text
        assert ">orders<" not in r.text

    @staticmethod
    def _chip_html(body: str) -> str:
        """Slice out just the filter-chip element, so assertions on its
        href/classes can't be satisfied by an unrelated `?tab=` link
        elsewhere on the page (the tab nav, cross-links, ...)."""
        start = body.index('data-testid="slb-filter-chip"')
        # back up to the start of the enclosing <div ...>
        start = body.rindex("<div", 0, start)
        end = body.index("</div>", start) + len("</div>")
        return body[start:end]

    def test_active_filter_renders_a_removable_chip(self, seeded_app):
        """A8 (issue #1707): tabs drop `q` on click with no indication it was
        ever applied. A removable chip above the table makes the active
        filter visible; its "x" links to the same tab without `q`. It is now
        the page's only removable-filter control — the old `Clear`
        link/search-box combo was redundant with it and was removed."""
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}?tab=metrics&q=Orders", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert 'data-testid="slb-filter-chip"' in r.text
        chip_html = self._chip_html(r.text)
        assert "Orders" in chip_html
        # The remove link must drop `q`, not merely restate it — scoped to
        # the chip element, not the page (the tab nav also links `?tab=metrics`).
        assert f'href="/semantic-layer/{_SLUG}?tab=metrics"' in chip_html
        assert "q=Orders" not in chip_html
        # The redundant `Clear` control next to the search box is gone.
        assert ">Clear<" not in r.text

    def test_no_filter_chip_when_q_is_absent(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}?tab=metrics", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert 'data-testid="slb-filter-chip"' not in r.text

    def test_filter_chip_escapes_special_characters_in_q(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(
            f"/semantic-layer/{_SLUG}?tab=metrics&q=%3Cscript%3Ealert(1)%3C/script%3E",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200
        assert "<script>alert(1)</script>" not in r.text
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in r.text

    def test_filter_chip_caps_width_and_ellipsizes_a_long_value(self, seeded_app):
        """A long `q` must not overflow the chip's fixed-height pill — the
        value span carries the same max-width + ellipsis guard as the
        library page's `.fbar-chip__vals` (filter_toolbar.css)."""
        _seed_model()
        c = seeded_app["client"]
        long_q = "x" * 400
        r = c.get(f"/semantic-layer/{_SLUG}?tab=metrics&q={long_q}", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        chip_html = self._chip_html(r.text)
        assert long_q in chip_html
        assert "slb-filter-chip__value" in chip_html
        style_block = r.text[: r.text.index("</style>")]
        assert "max-width: 22rem" in style_block
        assert "text-overflow: ellipsis" in style_block
        assert "white-space: nowrap" in style_block

    def test_constraints_filter_matches_the_constraints_own_name(self, seeded_app):
        """Devin #1398: the constraint's own name (the linked first column) must
        be searchable, not only the metric names it applies to."""
        _seed_model()
        c = seeded_app["client"]
        # `region` appears in the constraint name (region_filter_required) but
        # not in its metrics (["revenue"]); before the fix this returned nothing.
        r = c.get(f"/semantic-layer/{_SLUG}?tab=constraints&q=region", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "region_filter_required" in r.text

    def test_relationships_filter_matches_the_relationships_own_name(self, seeded_app):
        """Devin #1398: the relationship's own name must be searchable too."""
        _seed_model()
        c = seeded_app["client"]
        r = c.get(
            f"/semantic-layer/{_SLUG}?tab=relationships&q=orders_to_customers",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200
        assert "orders_to_customers" in r.text

    def test_relationship_tab_does_not_link_an_undeclared_dataset(self, seeded_app):
        """Devin #1398: a relationship side naming a dataset not declared in the
        document renders as plain text, not a link that 404s — the same guard
        the object-detail page already applies."""
        doc = {
            "semantic_model": [
                {
                    "name": "rel",
                    "datasets": [{"name": "orders", "fields": []}],  # 'ghost' is NOT declared
                    "relationships": [
                        {"name": "o2g", "from": "orders", "to": "ghost", "from_columns": ["id"], "to_columns": ["id"]}
                    ],
                }
            ]
        }
        _seed_document("rel", doc)
        c = seeded_app["client"]
        r = c.get("/semantic-layer/rel?tab=relationships", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "/semantic-layer/rel/dataset:orders" in r.text  # declared side links
        assert "dataset:ghost" not in r.text  # undeclared side is plain text, not a link
        assert "ghost" in r.text  # but is still shown
        # the dangling target would 404 if it had been linked and clicked
        assert c.get("/semantic-layer/rel/dataset:ghost", headers=_auth(seeded_app["admin_token"])).status_code == 404

    def test_metrics_cross_link_resolves_dataset_name_to_its_source_id(self, seeded_app):
        """Devin #1398: an imported model binds a metric to a dataset by that
        dataset's source id, not its friendly name. The per-dataset cross-link
        (`?tab=metrics&q=<dataset name>`) must resolve name → source so the
        metric still shows — and the vendor tag is read case-insensitively, so
        BOTH the canonical `AGNES` and the lower-case `agnes` the skill docs
        show resolve (the filter reads via the casefolding
        `agnes_extension_payload`, not the projector's case-sensitive helper)."""
        doc = {
            "semantic_model": [
                {
                    "name": "imported",
                    "datasets": [{"name": "Orders", "source": "in.c-main.orders", "fields": []}],
                    "metrics": [
                        {
                            "name": "gross_revenue",
                            "expression": {"dialects": [{"dialect": "duckdb", "expression": "SUM(amount)"}]},
                            # canonical upper-case tag the Keboola adapter emits
                            "custom_extensions": [
                                {"vendor_name": "AGNES", "data": json.dumps({"dataset": "in.c-main.orders"})}
                            ],
                        },
                        {
                            "name": "net_revenue",
                            "expression": {"dialects": [{"dialect": "duckdb", "expression": "SUM(net)"}]},
                            # lower-case tag, exactly as the skill docs show it
                            "custom_extensions": [
                                {"vendor_name": "agnes", "data": json.dumps({"dataset": "in.c-main.orders"})}
                            ],
                        },
                    ],
                }
            ]
        }
        _seed_document("imported", doc, source="keboola_metastore")
        c = seeded_app["client"]
        r = c.get("/semantic-layer/imported?tab=metrics&q=Orders", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "gross_revenue" in r.text  # AGNES-tagged binding resolves
        assert "net_revenue" in r.text  # agnes-tagged binding resolves too

    def test_multi_model_document_shows_every_models_objects(self, seeded_app):
        """Devin #1398: a row declaring more than one semantic_model must show
        all of their objects (like the read tools flatten), not only the first
        — including constraints riding a later model's custom_extensions."""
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
        c = seeded_app["client"]
        ds = c.get("/semantic-layer/multi?tab=datasets", headers=_auth(seeded_app["admin_token"]))
        assert "alpha" in ds.text and "beta" in ds.text
        mx = c.get("/semantic-layer/multi?tab=metrics", headers=_auth(seeded_app["admin_token"]))
        assert "m_alpha" in mx.text and "m_beta" in mx.text
        # The constraint rides the SECOND model's custom_extensions — proves
        # model_constraints aggregates across every model, not just the first.
        cx = c.get("/semantic-layer/multi?tab=constraints", headers=_auth(seeded_app["admin_token"]))
        assert "c_beta" in cx.text

    def test_shared_slug_drills_into_the_row_the_caller_can_read(self, seeded_app):
        """Devin #1398: two models can share a slug (unique only per source).
        The drill-down resolves to the newest row THIS caller can read — not
        the newest overall — so a card the analyst can see never 404s or opens
        a row they lack a grant on."""
        doc_a = {"semantic_model": [{"name": "A", "datasets": [{"name": "alpha_ds", "fields": []}]}]}
        doc_b = {"semantic_model": [{"name": "B", "datasets": [{"name": "beta_ds", "fields": []}]}]}
        a = _seed_document("dup", doc_a, source="manual")
        _seed_document("dup", doc_b, source="ossie_git")  # coexists (different source), newer, no grant
        _grant_model(a["id"])  # the analyst can read only A
        c = seeded_app["client"]
        r = c.get("/semantic-layer/dup", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200  # would 404 if it resolved B (the newest overall) instead
        assert "alpha_ds" in r.text
        assert "beta_ds" not in r.text

    @pytest.mark.parametrize("tab", ["datasets", "metrics", "constraints", "relationships", "glossary"])
    def test_filtered_no_match_renders_nothing_found_not_empty(self, seeded_app, tab):
        """A3 (issue #1707): a `q` that matches nothing IN A NON-EMPTY
        collection is a filter collapse, not a genuinely empty collection —
        the exact distinction the shared `state.panel` vocabulary exists to
        keep visible. Must render `nothing_found`, never `empty`, with the
        filter value itself part of the copy (the removable chip above the
        table also carries it). `_seed_model()` carries one row of every
        object type, so every tab's universe is non-empty here."""
        _seed_model()
        c = seeded_app["client"]
        r = c.get(
            f"/semantic-layer/{_SLUG}?tab={tab}&q=no_such_thing_at_all",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200
        assert 'data-state-kind="nothing_found"' in r.text
        assert 'data-state-kind="empty"' not in r.text
        assert "no_such_thing_at_all" in r.text

    @pytest.mark.parametrize("tab", ["datasets", "metrics", "constraints", "relationships", "glossary"])
    def test_unfiltered_empty_collection_renders_empty_not_nothing_found(self, seeded_app, tab):
        """A3 (issue #1707): a tab with no `q` and zero rows is the collection
        itself being empty, never a filter collapse. Must render `empty`."""
        _seed_document(
            "blank", {"semantic_model": [{"name": "blank", "datasets": [], "metrics": [], "relationships": []}]}
        )
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/blank?tab={tab}", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert 'data-state-kind="empty"' in r.text
        assert 'data-state-kind="nothing_found"' not in r.text

    def test_empty_collection_with_a_nonblank_filter_still_renders_empty(self, seeded_app):
        """A3 follow-up (issue #1707): NOTHING_FOUND is defined as zero matches
        out of a NON-EMPTY universe. A `q` present against an ALREADY-empty
        collection (zero datasets regardless of any filter) must still render
        `empty`, not `nothing_found` — the filter isn't what's to blame here,
        the collection is. Guards the `counts.<type>` half of the predicate."""
        _seed_document(
            "blank", {"semantic_model": [{"name": "blank", "datasets": [], "metrics": [], "relationships": []}]}
        )
        c = seeded_app["client"]
        r = c.get(
            "/semantic-layer/blank?tab=datasets&q=anything",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200
        assert 'data-state-kind="empty"' in r.text
        assert 'data-state-kind="nothing_found"' not in r.text

    def test_whitespace_only_filter_on_empty_collection_still_renders_empty(self, seeded_app):
        """A3 follow-up (issue #1707): the router only filters on `q.strip()`
        (a whitespace-only `q` filters nothing), but the template used to
        branch on the raw, unstripped `q` — so a whitespace `q` against an
        empty collection rendered `nothing_found` naming a "filter" that
        never actually ran. Guards the `q.strip()` half of the predicate."""
        _seed_document(
            "blank", {"semantic_model": [{"name": "blank", "datasets": [], "metrics": [], "relationships": []}]}
        )
        c = seeded_app["client"]
        r = c.get(
            "/semantic-layer/blank?tab=datasets&q=%20%20%20",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200
        assert 'data-state-kind="empty"' in r.text
        assert 'data-state-kind="nothing_found"' not in r.text

    def test_detach_button_hidden_with_explanatory_note_on_duckdb_backend(self, seeded_app, monkeypatch):
        """On a DuckDB-backed instance, `detach_semantic_model` raises
        `RequiresPostgresBackend` (a 501) -- the toolbar must not offer a
        control that dead-ends there. `seeded_app` runs on DuckDB by
        default (no monkeypatch needed to prove the DuckDB-backend case)."""
        import src.repositories as repos

        monkeypatch.setattr(repos, "use_pg", lambda: False)
        _seed_model(id="manual/_/imp", slug="imp_retail", source="keboola_metastore")
        r = seeded_app["client"].get("/semantic-layer/imp_retail", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200, r.text
        assert 'id="slb-detach-btn"' not in r.text
        assert "requires the Postgres app-state backend" in r.text

    def test_detach_button_shown_on_pg_backend(self, seeded_app, monkeypatch):
        """Simulate the PG-backend render without a live Postgres: seed and
        resolve the row on the (default, DuckDB) test backend, then swap in
        a lookup that returns that row untouched while `use_pg()` reports
        True -- isolating the template decision from the actual repo
        backend selection (which forcing `use_pg()` globally would otherwise
        route through a real Postgres connection for auth too, per
        `app.auth.pat_resolver.resolve_token_to_user` -> `users_repo()`)."""
        import app.web.router as web_router
        import src.repositories as repos
        from app.auth.dependencies import get_current_user

        row = _seed_model(id="manual/_/imp2", slug="imp_retail2", source="keboola_metastore")
        admin_user = {"id": "admin1", "email": "admin@test.com", "is_admin": True}
        client = seeded_app["client"]
        client.app.dependency_overrides[get_current_user] = lambda: admin_user
        monkeypatch.setattr(web_router, "_readable_model_by_slug", lambda slug, user, conn: row)
        monkeypatch.setattr(repos, "use_pg", lambda: True)
        r = client.get("/semantic-layer/imp_retail2")
        assert r.status_code == 200, r.text
        assert 'id="slb-detach-btn"' in r.text
        assert "requires the Postgres app-state backend" not in r.text


class TestObjectDetail:
    def test_dataset_object_renders_fields_table_and_all_five_ai_groups(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}/dataset:orders", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        body = r.text
        # Fields table: name, type, role, description.
        assert "order_id" in body
        assert "order_date" in body
        assert "Primary key" in body
        assert "Time dimension" in body
        assert "Primary key of orders." in body
        # All five AI groups, including the negative signal.
        assert "Keywords" in body
        assert "Synonyms" in body
        assert "Anti-keywords" in body
        assert "Hints" in body
        assert "Warnings" in body
        assert "refund" in body  # an anti_keywords value actually rendered
        assert "sales orders" in body  # a synonyms value
        assert "Join via customer_id" in body  # a hints value
        assert "Excludes refunds" in body  # a warnings value

    def test_anti_keywords_group_renders_even_when_empty(self, seeded_app):
        """The negative signal must render as an empty group, not vanish,
        when a document declares no anti_keywords."""
        from src.repositories import semantic_model_repo

        doc = _document_json("no_anti")
        del doc["semantic_model"][0]["datasets"][0]["ai_context"]["anti_keywords"]
        semantic_model_repo().upsert(
            id="manual/_/no_anti",
            slug="no_anti",
            name="no_anti",
            description=None,
            document="# fixture",
            document_json=doc,
            spec_version="0.2.0.dev0",
            content_hash="hash-no-anti",
            source="manual",
            source_ref=None,
            status="valid",
            validation_errors=None,
            validated_at=None,
        )
        c = seeded_app["client"]
        r = c.get("/semantic-layer/no_anti/dataset:orders", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "Anti-keywords" in r.text
        assert "None declared." in r.text

    def test_metric_object_renders_sql_and_dialect(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}/metric:revenue", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "SUM(amount)" in r.text
        assert "duckdb" in r.text

    def test_relationship_object_links_both_sides(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}/relationship:orders_to_customers", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        body = r.text
        assert 'href="/semantic-layer/retail/dataset:orders"' in body
        assert 'href="/semantic-layer/retail/dataset:customers"' in body

    def test_relationship_object_links_carry_a_pin_when_given_one(self, seeded_app):
        """Devin review, #2534 follow-on: each side's link must thread a
        caller-supplied `model_id` forward too, so a reader who followed a
        `source_ref`-pinned link into a duplicate-slug model does not lose
        it one hop further in."""
        row = _seed_model()
        c = seeded_app["client"]
        r = c.get(
            f"/semantic-layer/{_SLUG}/relationship:orders_to_customers?model_id={row['id']}",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200
        body = r.text
        assert f'href="/semantic-layer/retail/dataset:orders?model_id={quote(row["id"])}"' in body
        assert f'href="/semantic-layer/retail/dataset:customers?model_id={quote(row["id"])}"' in body

    def test_relationship_ai_context_instructions_are_rendered(self, seeded_app):
        """Devin #1398: a relationship renders the AI-context panel, so its
        `ai_context.instructions`/examples must show — not be dropped while the
        panel says 'None declared.'"""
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
        c = seeded_app["client"]
        r = c.get("/semantic-layer/rels/relationship:o2c", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "never on email" in r.text
        assert "orders.customer_id = customers.customer_id" in r.text

    def test_constraint_object_severity_uses_fast_tooltip_not_title(self, seeded_app):
        """A7 (issue #1707): same fix as the constraints tab header, applied to
        the badge on the constraint object page — no `title=`, a `[data-tip]`
        + `aria-label` pair (same text, the repo convention) and a short
        one-sentence summary. No `role="note"` here either, for consistency
        with the other `[data-tip]` sites in the repo, none of which use it."""
        _seed_model()
        c = seeded_app["client"]
        r = c.get(
            f"/semantic-layer/{_SLUG}/constraint:region_filter_required", headers=_auth(seeded_app["admin_token"])
        )
        assert r.status_code == 200
        body = r.text
        span_match = re.search(r'<span class="badge[^"]*"[^>]*>error</span>', body)
        assert span_match, "severity badge not found"
        span_tag = span_match.group(0)
        assert "title=" not in span_tag
        assert 'role="note"' not in span_tag
        tip_match = re.search(r'data-tip="([^"]+)"', span_tag)
        assert tip_match, "severity badge is missing data-tip"
        tip_text = tip_match.group(1)
        assert len(tip_text) < 160
        assert "enforcement is soft" in tip_text
        aria_match = re.search(r'aria-label="([^"]+)"', span_tag)
        assert aria_match, "severity badge is missing aria-label"
        assert aria_match.group(1) == tip_text
        # The fuller nuance moved to a short note under the panel.
        assert "statically checkable today" in body

    def test_untyped_extension_values_render_on_both_object_reads(self, seeded_app):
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
                                        {
                                            "name": 404,
                                            "constraint_type": 7,
                                            "description": 12,
                                            "rule": "x > 0",
                                        }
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
        c = seeded_app["client"]
        headers = _auth(seeded_app["admin_token"])

        page = c.get("/semantic-layer/untyped/constraint:404", headers=headers)
        assert page.status_code == 200
        assert "&middot; 7</p>" in page.text

        api = c.get("/api/semantic-models/untyped/objects/constraint:404", headers=headers)
        assert api.status_code == 200
        body = api.json()
        assert body["object_name"] == "404"
        assert body["description"] == "12"
        assert body["constraint"]["constraint_type"] == "7"

        glossary = c.get("/api/semantic-models/untyped/objects/glossary:2026", headers=headers)
        assert glossary.status_code == 200
        assert glossary.json()["object_name"] == "2026"
        assert c.get("/semantic-layer/untyped/glossary:2026", headers=headers).status_code == 200

    def test_object_name_with_a_slash_is_reachable(self, seeded_app):
        """Devin #1398: an object name/term carrying a `/` (a glossary phrase
        like "ARR/MRR") must open its detail page — the object_id is a `:path`
        parameter split on the first colon, so the slash no longer 404s."""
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
        r = c.get("/semantic-layer/gl/glossary:ARR/MRR", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "Recurring revenue, annual or monthly." in r.text

    def test_imported_source_shows_readonly_badge_and_no_edit_controls(self, seeded_app):
        _seed_model(id="manual/_/kb2", slug="kb_retail2", source="keboola_metastore")
        c = seeded_app["client"]
        r = c.get("/semantic-layer/kb_retail2/dataset:orders", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        body = r.text
        assert "Imported from Keboola" in body
        assert "read-only" in body
        # No write affordance anywhere on the page — this increment is
        # rendering-only, no edit controls exist for any model, imported or
        # native.
        for marker in ('method="post"', ">Edit<", ">Save<", ">Delete<", "/api/admin/semantic-models"):
            assert marker not in body, f"unexpected edit affordance: {marker!r}"

    def test_imported_object_points_back_to_the_model_for_the_write_path(self, seeded_app):
        """#2534: the "Imported … read-only" badge said nothing about where a
        real write affordance (the model's own detach escape hatch) lives —
        add a small pointer, not a duplicate explanation."""
        _seed_model(id="manual/_/kb3", slug="kb_retail3", source="keboola_metastore")
        c = seeded_app["client"]
        r = c.get("/semantic-layer/kb_retail3/dataset:orders", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        body = r.text
        assert "see the model" in body
        assert 'href="/semantic-layer/kb_retail3?tab=datasets"' in body

    def test_native_source_has_no_imported_badge(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}/dataset:orders", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "Imported from" not in r.text
        assert ">Created in Agnes<" in r.text

    def test_unknown_object_type_is_404(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}/bogus:orders", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 404

    def test_unknown_object_name_is_404(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}/dataset:does-not-exist", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 404

    def test_non_admin_without_a_grant_gets_404_on_direct_object_access(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get(f"/semantic-layer/{_SLUG}/dataset:orders", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 404


def _side_row(body: str, key: str) -> str | None:
    """The value of one `detail.side_rows` row in the right rail, or None when
    the row was not rendered (the macro drops a row with an empty value)."""
    m = re.search(
        r'<span class="detail-side__key">' + re.escape(key) + r"</span>\s*"
        r'<span class="detail-side__val">(.*?)</span>',
        body,
        re.DOTALL,
    )
    return m.group(1).strip() if m else None


class TestObjectDetailScaffold:
    """A5/N6 (issue #1707): the object page renders through the SHARED detail
    scaffold (`macros/_detail.html`) like the dozen other detail pages, instead
    of hand-building `.slb-panel` cards.

    Two consequences a reader can see: the model's provenance is in the right
    rail (`detail.side_rows`), which is where every other detail page keeps its
    facts; and an admin gets a `detail.manage` cluster with the doors to the
    pages that own the model's source, health and sync — previously URLs they
    had to type by hand.
    """

    _MANAGE = re.compile(r'<section class="detail-side detail-manage" data-manage>.*?</section>', re.DOTALL)

    def _object(self, seeded_app, token: str, path: str = f"/semantic-layer/{_SLUG}/dataset:orders"):
        return seeded_app["client"].get(path, headers=_auth(token))

    def test_object_sections_render_through_the_shared_section_macro(self, seeded_app):
        _seed_model()
        r = self._object(seeded_app, seeded_app["admin_token"])
        assert r.status_code == 200, r.text
        body = r.text
        assert 'class="ds-card detail-section"' in body
        assert '<h2 class="detail-section__title">' in body
        # The hand-rolled panel container is gone — that was the finding.
        assert "slb-panel" not in body

    def test_every_object_type_uses_the_section_macro(self, seeded_app):
        _seed_model()
        for object_id in (
            "dataset:orders",
            "metric:revenue",
            "relationship:orders_to_customers",
            "constraint:region_filter_required",
            "glossary:ARR",
        ):
            r = self._object(seeded_app, seeded_app["admin_token"], f"/semantic-layer/{_SLUG}/{object_id}")
            assert r.status_code == 200, object_id
            assert '<h2 class="detail-section__title">' in r.text, object_id
            assert "slb-panel" not in r.text, object_id

    def test_rail_carries_the_models_provenance(self, seeded_app):
        _seed_model(
            id="manual/_/kb3",
            slug="kb_retail3",
            source="keboola_metastore",
            source_ref="workspace-1",
        )
        r = self._object(seeded_app, seeded_app["admin_token"], "/semantic-layer/kb_retail3/dataset:orders")
        assert r.status_code == 200, r.text
        body = r.text
        assert _side_row(body, "Source") == "Keboola"
        assert _side_row(body, "Source ref") == "workspace-1"
        model_row = _side_row(body, "Model") or ""
        assert 'href="/semantic-layer/kb_retail3"' in model_row
        assert "kb_retail3" in model_row
        # `sync_mode` is a Postgres-only column, so a DuckDB-backed instance
        # reads back as the synced default rather than blowing up.
        assert "Synced" in (_side_row(body, "Sync") or "")

    def test_source_ref_row_is_dropped_when_the_model_has_none(self, seeded_app):
        _seed_model()
        r = self._object(seeded_app, seeded_app["admin_token"])
        assert r.status_code == 200, r.text
        assert _side_row(r.text, "Source ref") is None

    def test_native_model_has_no_source_row(self, seeded_app):
        """The hero badge already states the provenance; a rail row repeating
        it teaches the reader that the rail restates the header."""
        _seed_model()
        r = self._object(seeded_app, seeded_app["admin_token"])
        assert r.status_code == 200, r.text
        assert ">Created in Agnes<" in r.text  # the header still states it
        assert _side_row(r.text, "Source") is None

    def test_detached_model_says_so_in_the_rail(self, seeded_app, monkeypatch):
        """A model an admin took off sync is the case this row exists for. The
        `sync_mode` column is Postgres-only (A3 ratchet), so the detached row is
        injected here rather than seeded — what is under test is that the
        template renders the state, which is where it was missing."""
        import app.web.router as web_router

        _seed_model()
        real = web_router._readable_model_by_slug

        def _detached(slug, user, conn):
            row = real(slug, user, conn)
            return None if row is None else {**row, "sync_mode": "detached"}

        monkeypatch.setattr(web_router, "_readable_model_by_slug", _detached)
        r = self._object(seeded_app, seeded_app["admin_token"])
        assert r.status_code == 200, r.text
        sync = _side_row(r.text, "Sync") or ""
        assert "Detached" in sync
        assert "Synced" not in sync

    def test_admin_gets_the_manage_cluster_with_one_door(self, seeded_app):
        """`manage()`'s contract: instance-scoped work goes behind ONE
        `admin_href`, and `actions` are reserved for actions on the object
        itself — which this read-only page has none of."""
        _seed_model()
        r = self._object(seeded_app, seeded_app["admin_token"])
        assert r.status_code == 200, r.text
        block = self._MANAGE.search(r.text)
        assert block, "admin is missing the manage cluster"
        manage = block.group(0)
        assert 'href="/admin/semantic-layer"' in manage
        assert "Semantic layer health" in manage
        assert "detail-manage__body" not in manage, "the cluster grew an action list again"

    def test_non_admin_gets_no_manage_cluster(self, seeded_app):
        row = _seed_model()
        _grant_model(row["id"])
        r = self._object(seeded_app, seeded_app["analyst_token"])
        assert r.status_code == 200, r.text
        assert not self._MANAGE.search(r.text), "non-admin was offered admin management links"
        assert "/admin/semantic-layer" not in r.text


class TestObjectDetailLegacyTheme:
    """The scaffold's gating rule: the rail and the redesign-only header
    affordances do not exist on a non-paper instance, so anything they carry
    must still reach the legacy page through an ungated slot. The object type
    is the one such fact here — the header this page replaced printed it
    ungated as part of "<model> · <type>"."""

    @pytest.fixture(autouse=True)
    def _legacy_theme(self, monkeypatch):
        monkeypatch.setenv("AGNES_INSTANCE_THEME", "blue")

    def test_legacy_header_still_names_the_object_type(self, seeded_app):
        _seed_model()
        r = seeded_app["client"].get(
            f"/semantic-layer/{_SLUG}/constraint:region_filter_required",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200, r.text
        body = r.text
        assert "detail-cols" not in body, "the rail must not render on the legacy path"
        # The type, in the hero's ungated meta line...
        meta = re.search(r'<div class="detail-hero__meta">(.*?)</div>', body, re.DOTALL)
        assert meta, "legacy hero has no meta line"
        assert "Constraint" in meta.group(1)
        # ...and the model name, still in the ungated back link.
        assert f'class="detail-back" href="/semantic-layer/{_SLUG}?tab=constraints"' in body
        assert _SLUG in body

    def test_legacy_dataset_source_heading_is_not_reworded(self, seeded_app):
        """ "Source table" disambiguates the heading from the rail's provenance
        row; with no rail there is no collision, so the legacy heading keeps
        the word it has always had."""
        _seed_model()
        r = seeded_app["client"].get(
            f"/semantic-layer/{_SLUG}/dataset:orders",
            headers=_auth(seeded_app["admin_token"]),
        )
        assert r.status_code == 200, r.text
        assert "Source table" not in r.text
        assert re.search(r'<h2 class="detail-section__title">.*?Source</h2>', r.text, re.DOTALL)


class TestLibraryEntryPoint:
    """Inbound-link guard, same bug class ``tests/test_web_nav_agents.py``
    guards against: a route is not a shipped page until something links to it.
    `/semantic-layer` is not a rail row (design-system.md's rail is fixed rows;
    a new content surface reaches the caller through an existing destination),
    so the Library is where it hangs — for both admin and non-admin, since this
    is a read-tier page and not admin-only.

    WHERE it hangs changed. #1707 N3 hung it on per-model ROWS in a "Semantic
    models" section, which meant a caller who could read no document was
    offered no link at all (Devin #1398 — correct, given rows). The layer is
    now a page-level Definitions row whose door is the flat registry, so the
    link no longer depends on document readability: everyone with definitions
    gets in, and the models are one tab away once they are there. The negative
    guard survives in the form that still means something — no MODEL link for
    a caller who cannot read that model."""

    def test_semantic_layer_linked_from_library_for_non_admin_with_a_grant(self, seeded_app):
        row = _seed_model()
        _grant_model(row["id"])
        _seed_metric()
        c = seeded_app["client"]
        r = c.get("/library", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200
        assert 'class="lib-defs__cta" href="/semantic-layer' in r.text

    def test_no_link_for_a_non_admin_who_can_read_no_model(self, seeded_app):
        """Devin #1398: the footer link is gated on readability, so a caller
        with no grant is not sent to an empty browse page."""
        _seed_model()  # instance has a model, but this analyst has no grant
        c = seeded_app["client"]
        r = c.get("/library", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200
        assert 'href="/semantic-layer/retail"' not in r.text

    def test_model_links_gated_independently_of_the_definitions_rendering(self, seeded_app):
        """Devin #1398 (template): the two are gated separately. A caller with
        visible metrics but no readable model gets the section and its
        registry links WITHOUT any model row — the earlier negative test
        passed only because the seeded instance had zero metrics."""
        _seed_metric()  # a visible metric forces the section to render
        _seed_model()  # a model exists, but this analyst has no grant on it
        c = seeded_app["client"]
        r = c.get("/library", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200
        assert "/semantic-layer?tab=all_metrics" in r.text  # the section did render
        assert 'href="/semantic-layer/retail"' not in r.text  # but no model row

    def test_semantic_layer_linked_from_library_for_admin(self, seeded_app):
        _seed_model()
        c = seeded_app["client"]
        r = c.get("/library", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert 'class="lib-defs__cta" href="/semantic-layer' in r.text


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

    def test_a_non_admin_is_told_how_many_models_they_can_read(self, seeded_app):
        """The primary case. Two models exist, the analyst is granted one, and
        the sentence states 1 — the count is a visibility property, so the
        assertion that matters runs as a caller narrowed by construction."""
        granted = _seed_model()
        _seed_model(id="manual/_/finance", slug="finance")  # no grant for this analyst
        _grant_model(granted["id"])
        _seed_metric()
        r = seeded_app["client"].get("/library", headers=_auth(seeded_app["analyst_token"]))
        assert r.status_code == 200
        counts = self._counts(r.text)
        assert "1 semantic model," in counts
        # The model they cannot read is not counted, and the singular is not
        # pluralised on the way out.
        assert "2 semantic models" not in counts
        assert "1 semantic models" not in counts

    def test_an_admin_is_told_about_both(self, seeded_app):
        """Positive control for the case above: the analyst's 1 is a grant
        filtering the pair, not a page that can only ever say one."""
        _seed_model()
        _seed_model(id="manual/_/finance", slug="finance")
        _seed_metric()
        r = seeded_app["client"].get("/library", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "2 semantic models," in self._counts(r.text)

    def test_two_rows_sharing_a_slug_are_one_model(self, seeded_app):
        """Counted per slug, because the Models tab dedupes its cards to the
        newest readable row per slug (Devin #1398). Counting rows here would
        state a number the destination contradicts one click later."""
        _seed_model()
        _seed_document(_SLUG, _document_json(_SLUG), source="ossie_git")
        _seed_metric()
        r = seeded_app["client"].get("/library", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        assert "1 semantic model," in self._counts(r.text)

    def test_no_model_means_no_clause_rather_than_a_zero(self, seeded_app):
        """ "0 semantic models" beside a populated registry describes an
        instance whose flat definitions were written by hand — true, and not
        what this line is for."""
        _seed_metric()
        r = seeded_app["client"].get("/library", headers=_auth(seeded_app["admin_token"]))
        assert r.status_code == 200
        counts = self._counts(r.text)
        assert "semantic model" not in counts
        assert counts.strip().startswith("1 metric")


class TestRegistryBackLink:
    """The other half of the #1707 N4 deep link: a metric object page points
    back at the same metric's row in the flat registry, which carries the SQL
    Agnes composed, the synonyms and the source badge this page does not show.

    The registry is the model list's "All metrics" tab since the fold (#1707
    N5), so the link carries its term in the QUERY STRING (`?tab=all_metrics&
    q=<name>`) rather than the old `?q=<name>#metrics` — a fragment never
    reaches the server and so could never have chosen the tab. The old shape
    still lands, through the 308 on `/catalog/semantics`.

    Offered only when the metric actually projected — a metric whose only
    expression is in an unusable dialect, or one the projector skipped, has no
    registry row to return to."""

    _BACK = 'href="/semantic-layer?tab=all_metrics&amp;q=revenue"'

    def _seed_projected_metric(self) -> None:
        from src.repositories import metric_repo

        # The id `src/semantic/projection.py::projected_metric_id` writes for
        # the fixture document's `revenue` metric.
        metric_repo().create(
            id=f"manual/_/{_SLUG}/revenue",
            name="revenue",
            display_name="Revenue",
            category=_SLUG,
            sql="SELECT SUM(amount) FROM orders",
            source="manual",
        )

    def _object(self, seeded_app, path: str = f"/semantic-layer/{_SLUG}/metric:revenue"):
        return seeded_app["client"].get(path, headers=_auth(seeded_app["admin_token"]))

    def test_metric_object_page_links_back_to_its_registry_row(self, seeded_app):
        _seed_model()
        self._seed_projected_metric()
        r = self._object(seeded_app)
        assert r.status_code == 200, r.text
        assert self._BACK in r.text

    def test_no_back_link_when_the_metric_never_projected(self, seeded_app):
        _seed_model()
        r = self._object(seeded_app)
        assert r.status_code == 200, r.text
        assert "?tab=all_metrics&amp;q=" not in r.text

    def test_no_back_link_when_the_registry_row_is_rbac_hidden(self, seeded_app):
        """`/catalog/semantics` drops a metric whose table is outside the
        caller's Data Package stack (#953), so an analyst who can read the
        model but not the table would land on an empty filter."""
        from src.repositories import metric_repo, table_registry_repo

        row = _seed_model()
        _grant_model(row["id"])
        table_registry_repo().register(
            id="orders_tbl",
            name="orders_tbl",
            description="test table",
            source_type="keboola",
            query_mode="materialized",
        )
        metric_repo().create(
            id=f"manual/_/{_SLUG}/revenue",
            name="revenue",
            display_name="Revenue",
            category=_SLUG,
            sql="SELECT SUM(amount) FROM orders_tbl",
            table_name="orders_tbl",
            source="manual",
        )
        r = seeded_app["client"].get(
            f"/semantic-layer/{_SLUG}/metric:revenue",
            headers=_auth(seeded_app["analyst_token"]),
        )
        assert r.status_code == 200, r.text
        assert "?tab=all_metrics&amp;q=" not in r.text

    def test_non_metric_object_carries_no_registry_link(self, seeded_app):
        _seed_model()
        self._seed_projected_metric()
        r = self._object(seeded_app, f"/semantic-layer/{_SLUG}/dataset:orders")
        assert r.status_code == 200, r.text
        assert "?tab=all_metrics&amp;q=" not in r.text


class TestEmptyStateVocabulary:
    """A3 (issue #1707): the legacy `.empty-state`/`.empty-state__*` markup
    across the three browse templates is retired in favor of the shared
    `macros/_state.html` → `state.panel(kind, ...)` vocabulary, which alone
    can tell a filter collapse (`nothing_found`) apart from a genuinely empty
    collection (`empty`) — the distinction the legacy markup could not
    express."""

    def test_no_legacy_empty_state_class_in_semantic_layer_templates(self):
        templates_dir = Path(__file__).resolve().parents[1] / "app" / "web" / "templates"
        offenders = {}
        for path in sorted(templates_dir.glob("semantic_layer_*.html")):
            text = path.read_text(encoding="utf-8")
            if "empty-state" in text:
                offenders[path.name] = text.count("empty-state")
        assert not offenders, f"legacy .empty-state markup still present: {offenders}"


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
        assert r.status_code == 308, r.text
        assert r.headers["location"] == "/semantic-layer?tab=all_metrics"

    def test_the_redirect_carries_the_deep_links_filter_term(self, seeded_app):
        """#1850's back links are ``?q=<name>#metrics``. The fragment never
        reaches the server, so the TAB has to ride the query string and ``q``
        has to survive — otherwise the reader lands on an unfiltered list."""
        r = self._get(seeded_app, "/catalog/semantics?q=revenue", follow_redirects=False)
        assert r.status_code == 308
        location = r.headers["location"]
        assert "tab=all_metrics" in location
        assert "q=revenue" in location

    def test_an_explicit_tab_on_the_old_url_is_not_overwritten(self, seeded_app):
        r = self._get(seeded_app, "/catalog/semantics?tab=all_glossary", follow_redirects=False)
        assert r.status_code == 308
        assert r.headers["location"] == "/semantic-layer?tab=all_glossary"

    def test_following_the_redirect_lands_on_a_rendered_page(self, seeded_app):
        _seed_metric("arr")
        r = self._get(seeded_app, "/catalog/semantics")
        assert r.status_code == 200
        assert "ARR" in r.text

    # ── The tabs ──────────────────────────────────────────────────────────
    def test_models_is_the_default_tab(self, seeded_app):
        _seed_model()
        body = self._get(seeded_app, "/semantic-layer").text
        assert 'href="/semantic-layer/retail"' in body

    def test_unknown_tab_falls_back_to_the_model_cards(self, seeded_app):
        _seed_model()
        body = self._get(seeded_app, "/semantic-layer?tab=nonsense").text
        assert 'href="/semantic-layer/retail"' in body

    def test_every_tab_offers_the_way_back_to_the_others(self, seeded_app):
        for tab in ("models", "all_metrics", "all_glossary"):
            body = self._get(seeded_app, f"/semantic-layer?tab={tab}").text
            # The strip is a segmented control now — buckets of one filtered
            # set — so the count rides its own badge instead of the label, and
            # it moves as the reader narrows.
            assert ">All metrics<" in body, tab
            assert ">All glossary<" in body, tab
            assert 'data-seg-count="all_metrics"' in body, tab

    def test_all_metrics_tab_lists_a_metric_with_no_document_behind_it(self, seeded_app):
        """The reason this could not be a deletion: ``metric_definitions``
        holds rows from every writer, and a hand-authored one appears on no
        model card."""
        _seed_metric("arr")
        body = self._get(seeded_app, "/semantic-layer?tab=all_metrics").text
        assert "ARR" in body
        assert 'id="metrics-list"' in body

    def test_all_glossary_tab_renders_the_glossary_panel(self, seeded_app):
        body = self._get(seeded_app, "/semantic-layer?tab=all_glossary").text
        assert 'id="glossary-list"' in body

    def test_the_glossary_source_sidebar_is_retired_for_the_shared_toolbar(self, seeded_app):
        """#1956 item 1, second pass. #2003 shipped it as a sidebar bucketed by
        the term's own `source`, and said so in its own comment: per-model
        attribution was "a #1956 follow-up, not invented here".

        This is that follow-up. The owning model is read from the DOCUMENT
        (`model_glossary`) — the one place that knows — so `source` stops being
        a stand-in for provenance and becomes one facet beside Model, in the
        same toolbar the Library and /chats use. The sidebar goes with it.
        """
        from src.repositories import glossary_repo

        glossary_repo().create(id="g1", term="ARR", definition="Annual recurring revenue.", source="manual")
        glossary_repo().create(id="g2", term="MRR", definition="Monthly recurring revenue.", source="ossie_git")
        glossary_repo().create(id="g3", term="NRR", definition="Net revenue retention.", source="ossie_git")

        body = self._get(seeded_app, "/semantic-layer?tab=all_glossary").text
        assert 'aria-label="Glossary sources"' not in body, "the bespoke sidebar is gone"
        assert "sl-cat-nav" not in body
        # …and Source is a real facet in the shared menu, with both values.
        assert 'data-cat="source"' in body
        assert 'data-facet="source"' in body
        assert 'value="manual"' in body and 'value="ossie_git"' in body

    def test_a_source_facet_offers_only_the_sources_present(self, seeded_app):
        """The sidebar's rule survives the move: no option for a source no
        stored term carries. In the shared engine it is stronger — a facet with
        fewer than two values does not render at all, because every row would
        match it."""
        from src.repositories import glossary_repo

        glossary_repo().create(id="g1", term="ARR", definition="Annual recurring revenue.", source="manual")

        body = self._get(seeded_app, "/semantic-layer?tab=all_glossary").text
        assert 'value="ossie_git"' not in body
        assert 'value="keboola_metastore"' not in body
        assert 'id="sl-filter-btn"' not in body, (
            "one source and one model: every facet has a single value, so the Filter button has nothing to open"
        )

    def test_the_metrics_tab_consumes_the_deep_links_q(self, seeded_app):
        _seed_metric("arr")
        body = self._get(seeded_app, "/semantic-layer?tab=all_metrics&q=arr").text
        assert "URLSearchParams(window.location.search).get('q')" in body

    # ── RBAC — the SAME row predicate, never a wider one ──────────────────
    def test_the_metrics_tab_applies_the_flat_pages_own_row_filter(self, seeded_app):
        """``_first_inaccessible_table`` (#953), unchanged: a metric bound to
        a table outside the caller's Data Package stack is dropped before the
        page groups anything."""
        from src.repositories import metric_repo, table_registry_repo

        table_registry_repo().register(
            id="orders_tbl",
            name="orders_tbl",
            description="test table",
            source_type="keboola",
            query_mode="materialized",
        )
        metric_repo().create(
            id="gated",
            name="gated_metric",
            display_name="Gated metric",
            category="revenue",
            sql="SELECT 1 FROM orders_tbl",
            table_name="orders_tbl",
        )
        assert "Gated metric" not in self._get(seeded_app, "/semantic-layer?tab=all_metrics", "analyst_token").text
        assert "Gated metric" in self._get(seeded_app, "/semantic-layer?tab=all_metrics").text

    def test_the_readable_model_sweep_runs_once_on_the_metrics_tab(self, seeded_app):
        """The memo from #1850: the model cards, the browse gate and the
        per-metric document links are three answers off ONE
        ``_can_read_model`` sweep, not three."""
        from app.api import semantic_models

        _seed_model()
        _seed_document("finance", _document_json("finance"))

        real = semantic_models._can_read_model
        seen: list[str] = []

        def counting(user, row, conn):
            seen.append(str(row.get("slug")))
            return real(user, row, conn)

        semantic_models._can_read_model = counting
        try:
            self._get(seeded_app, "/semantic-layer?tab=all_metrics")
        finally:
            semantic_models._can_read_model = real
        assert len(seen) == 2, f"expected one sweep over the two models, got {len(seen)}: {seen}"


class TestLibrarySemanticSection:
    """The semantic layer is NOT a Library section any more — it is a row.

    #1707 N3 made it one: a named section in a fixed slot, carrying the
    caller's readable models as rows. That was right about the footer aside it
    replaced (the last thing on an unbounded page, where a reader stops
    looking) and wrong about the section, for a reason the section could not
    express.

    A semantic model is not opt-in. ``src/claude_md.py`` writes every model the
    caller can read into the workspace document at session start, visibility
    comes from Data Package grants, and there is no ``semantic_model`` type in
    the Stack — so no "Add to my agents" exists for one. Every OTHER row in the
    Library has that opt-in state, and it is the defining property of the
    region. A block that is always on, sitting among rows whose whole point is
    that you chose them, reads as a member of a set it is not in.

    So it is stated once, above the toolbar, as a page-level row — and the
    models are listed by ``/semantic-layer``'s own Models tab, which can show
    their object counts, dialects and validation status. The tests below pin
    that inversion, and the two #1955 description-fallback tests move with it:
    the fallback still matters, it just has to be asserted where the model is
    rendered now.
    """

    def test_the_layer_is_not_a_section_and_carries_no_model_rows(self, seeded_app):
        row = _seed_model()
        _grant_model(row["id"])
        body = seeded_app["client"].get("/library", headers=_auth(seeded_app["analyst_token"])).text
        assert 'data-lib-sec="semantic_model"' not in body
        assert 'href="/semantic-layer/retail"' not in body, (
            "a model is listed by /semantic-layer's Models tab, not as a Library row"
        )

    def test_the_definitions_row_is_there_instead(self, seeded_app):
        _seed_metric()
        _seed_model()
        body = seeded_app["client"].get("/library", headers=_auth(seeded_app["admin_token"])).text
        assert 'id="lib-defs"' in body
        # Above the toolbar, not among the rows: it has no opt-in state, so it
        # cannot belong to the region whose rows are defined by having one.
        assert body.index('id="lib-defs"') < body.index('id="lib-item-count"')

    def test_the_row_states_the_counts_and_opens_them(self, seeded_app):
        """The counts are the only part of the block that is a fact about THIS
        instance rather than about the product, so they stay visible; the door
        lands on the tab they name."""
        _seed_metric()
        body = seeded_app["client"].get("/library", headers=_auth(seeded_app["admin_token"])).text
        counts = body.split('class="lib-defs__counts"', 1)[1].split("</span>", 1)[0]
        assert "metric" in counts
        assert 'class="lib-defs__cta" href="/semantic-layer?tab=all_metrics"' in body
        assert "/catalog/semantics" not in body, "the retired URL is a 308, never a link"

    def test_the_row_appears_with_definitions_but_no_readable_model(self, seeded_app):
        """A caller with visible metrics but no readable document still needs
        the door — the flat projection is what they can reach."""
        _seed_metric()
        _seed_model()  # no grant for this analyst
        body = seeded_app["client"].get("/library", headers=_auth(seeded_app["analyst_token"])).text
        assert 'id="lib-defs"' in body
        assert "/semantic-layer?tab=all_metrics" in body
        assert 'href="/semantic-layer/retail"' not in body

    def test_imported_model_with_a_blank_row_description_falls_back_to_the_document(self, seeded_app):
        """#1955, asserted where the model is rendered now. A row whose own
        ``description`` column is blank (every model a sync wrote before the
        import-time projection existed) used to render with no subtitle even
        though its document carries one."""
        doc = {
            "semantic_model": [
                {
                    "name": "kb_retail",
                    "description": "Imported from Keboola: retail domain.",
                    "datasets": [{"name": "orders", "fields": []}],
                }
            ]
        }
        _seed_document("kb_retail", doc, source="keboola_metastore")
        body = seeded_app["client"].get("/semantic-layer", headers=_auth(seeded_app["admin_token"])).text
        assert "Imported from Keboola: retail domain." in body

    def test_a_rows_own_description_is_not_overridden_by_the_document(self, seeded_app):
        """The row's own ``description`` column wins when both exist — the
        fallback is only for a blank column, never a silent override."""
        from src.repositories import semantic_model_repo

        row = _seed_model()  # stored description: "Retail domain: orders and customers."
        semantic_model_repo().update_document(
            row["id"],
            name=row["name"],
            description="Hand-edited row description.",
            document=row["document"],
            document_json=row["document_json"],
            spec_version=row["spec_version"],
            content_hash=row["content_hash"],
            validated_at=None,
        )
        body = seeded_app["client"].get("/semantic-layer", headers=_auth(seeded_app["admin_token"])).text
        assert "Hand-edited row description." in body
        assert "Retail domain: orders and customers." not in body


class TestTheModelFilterAnswersAsYouType:
    """It was the only search in the app that needed a button press.

    The form is server-side, so the answer cost a page load — while every
    other search on the platform (the Library, /chats, the Definitions page)
    filters on input. The rows are all rendered already, so the answer is on
    the page before the button is pressed.
    """

    def _get(self, seeded_app, path: str, token: str = "admin_token", **kw):
        return seeded_app["client"].get(path, headers=_auth(seeded_app[token]), **kw)

    def test_the_form_still_submits_without_js(self, seeded_app):
        """Progressive enhancement, not a replacement: the GET form and the
        server's `?q=` stay, so a deep link, a bookmark and a no-JS client
        behave exactly as before. The button is HIDDEN by the script, not
        removed from the markup — without JS it is the only way to submit."""
        _seed_model()
        body = self._get(seeded_app, f"/semantic-layer/{_SLUG}?tab=metrics").text
        assert '<form class="slb-filter" method="get"' in body
        assert 'id="slb-filter-submit"' in body, "the no-JS submit stays in the markup"
        assert "if (submit) submit.hidden = true;" in body, "…and the script hides it"

    def test_typing_filters_and_keeps_the_url_truthful(self, seeded_app):
        _seed_model()
        body = self._get(seeded_app, f"/semantic-layer/{_SLUG}?tab=metrics").text
        js = body.split("function apply()", 1)[1].split("\n    }", 1)[0]
        assert "r.hidden = !hit" in js
        assert "history.replaceState" in js, "typing must not fill history"
        assert "chip.hidden = !q" in js, (
            "the chip states the ACTIVE filter — left alone it shows whatever the last page load filtered on"
        )

    def test_enter_does_not_reload_the_page(self, seeded_app):
        """Submitting would fetch a state already on screen."""
        _seed_model()
        body = self._get(seeded_app, f"/semantic-layer/{_SLUG}?tab=metrics").text
        assert "form.addEventListener('submit', function (e) { e.preventDefault(); apply(); });" in body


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


def test_a_term_two_models_declare_does_not_claim_one_of_them(seeded_app):
    """`term_model[term] = slug` let the LAST model iterated win, so a term
    declared by two documents was stamped with whichever one dict ordering
    happened to reach last — a provenance claim decided by iteration order
    (Devin Review on #2070). The badge now names one deterministically AND
    says there are more."""
    from src.repositories import glossary_repo

    _seed_model_declaring("alpha-model", "Churn")
    _seed_model_declaring("zulu-model", "Churn")
    glossary_repo().create(id="g-churn", term="Churn", definition="Customers lost.")

    c = seeded_app["client"]
    r = c.get("/semantic-layer?tab=all_glossary", headers=_auth(seeded_app["admin_token"]))
    assert r.status_code == 200
    assert "+1 more" in r.text, "a term two documents declare must not be presented as belonging to one of them"
