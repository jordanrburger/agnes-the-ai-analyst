"""Tests for the /admin/data-sources "Add Keboola project" wizard page (#755).

Covers:
- Auth gate (admin loads, non-admin 403, unauthenticated redirect).
- Page-shell markers the JS hangs off.
- Vault-key-not-configured blocking banner + disabled affordance.
- Vault-key-configured: no banner, affordance enabled.
"""

from __future__ import annotations

from datetime import UTC

import pytest

from tests import _ds_page_source
from tests._admin_data_sources_source import (
    fetch_admin_data_sources_page,
    read_admin_data_sources_source,
)


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture(autouse=True)
def _reset_refresh_state():
    """`_refresh_state` is a module-level dict shared with the refresh
    endpoint tests — reset it around every test in this file too."""
    from app.api import keboola_semantic_layer_refresh as endpoint_module

    reset = {
        "run_id": None,
        "started_at": None,
        "last_completed_at": None,
        "last_status": None,
        "last_result": None,
    }
    endpoint_module._refresh_state.update(reset)
    yield
    endpoint_module._refresh_state.update(reset)


class TestDataSourcesPageAuth:

    def test_non_admin_cannot_load_page(self, seeded_app):
        c = seeded_app["client"]
        token = seeded_app["analyst_token"]
        resp = c.get("/_legacy/admin/data-sources", headers=_auth(token))
        assert resp.status_code == 403

    def test_unauthenticated_redirects(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/admin/data-sources", follow_redirects=False)
        assert resp.status_code in (302, 303, 307)


class TestMasterTokenCardTooltip:
    """A12 (#1707): the card's "Semantic-layer token" fact used a native
    `title=` — a 600ms+ OS-controlled show delay, invisible on touch. It must
    use the shared `[data-tip]` fast-tooltip mechanism instead: `data-tip` and
    `aria-label` carrying the same text, never `title` alongside it."""

    @staticmethod
    def _extract_function(tpl: str, signature: str) -> str:
        """Brace-matched extraction — a naive index-slice to the next known
        function name would false-fire on an unrelated `title=` introduced
        anywhere in between by a later, unrelated edit."""
        start = tpl.index(signature)
        depth = 0
        started = False
        for i in range(start, len(tpl)):
            ch = tpl[i]
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    return tpl[start : i + 1]
        raise AssertionError(f"unbalanced braces extracting {signature!r}")

    def _fact_fn(self, seeded_app) -> str:
        body = fetch_admin_data_sources_page(seeded_app)
        return self._extract_function(body, "function _masterTokenFactHtml(row) {")

    def test_uses_data_tip_and_aria_label_not_title(self, seeded_app):
        fn = self._fact_fn(seeded_app)
        assert "data-tip=" in fn
        assert "aria-label=" in fn
        assert "title=" not in fn
        tip = fn.split('data-tip="', 1)[1].split('"', 1)[0]
        label = fn.split('aria-label="', 1)[1].split('"', 1)[0]
        # The accessible name must PREFIX the visible label with the tip,
        # never replace it outright (WCAG 2.5.3 Label in Name) — the
        # library.html:83 precedent this was modeled on does the same.
        assert label.startswith("Semantic-layer token")
        assert label.endswith(tip)
        assert "master" in tip.lower()
        assert len(tip) < 160

    def test_a_derived_card_has_no_master_token_widget(self, seeded_app):
        """`_masterTokenFactHtml` is never called for a derived row (no
        stored connection to hold the secret in) — proving this here is what
        makes the pipeline-strip fallback to the plain link, rather than
        `toggleMasterToken`, for a derived card the only safe choice."""
        body = fetch_admin_data_sources_page(seeded_app)
        card = self._extract_function(body, "function _connectionCardHtml(row) {")
        derived_branch = card[: card.index("const c = _connector(row.source_type);")]
        assert "_masterTokenFactHtml" not in derived_branch


class TestDataSourcesPageCarriesNoSemanticStatusStrip:
    """No page-wide semantic-layer status band above the sources list.

    It used to render one — 'Semantic layer: Never synced yet.' / '… — OK.' /
    '… failed: <result>' at full width, in all three states (task 7 slim-down,
    #953 status visibility). The Data section now carries **Semantic layer as
    its own tab** in the same tab row, and every source card already carries a
    semantic cell in its pipeline strip, so the band was a third copy of the
    same fact — occupying the position directly above the list, which is the
    one an admin's eye lands on first.

    These invert the three cases the band was pinned for: whatever the recorded
    sync state, none of its sentences may reach this page. The Semantic layer
    DESTINATION must survive — removing the band must not remove the way there.
    """

    #: The band's own copy, per state. Absence of these is the contract; the
    #: bare words "Semantic layer" and "Never synced" stay legal, since the tab
    #: row and the per-card pipeline cells both use them.
    _BAND_COPY = ("Never synced yet.", "Last sync attempt", "— OK.")

    def _body(self, seeded_app):
        return fetch_admin_data_sources_page(seeded_app)

    def test_no_band_when_nothing_synced_yet(self, seeded_app):
        body = self._body(seeded_app)
        for copy in self._BAND_COPY:
            assert copy not in body
        assert "/admin/semantic-layer" in body

    def test_no_band_after_failed_sync(self, seeded_app):
        from app.api.keboola_semantic_layer_refresh import _record_completion

        _record_completion("error", "needs a master token")

        body = self._body(seeded_app)
        for copy in self._BAND_COPY:
            assert copy not in body
        # The failure detail belonged to the band — it must not leak onto the
        # page some other way now that the band is gone.
        assert "needs a master token" not in body
        assert "/admin/semantic-layer" in body

    def test_no_band_after_successful_sync(self, seeded_app):
        from app.api.keboola_semantic_layer_refresh import _record_completion

        _record_completion("ok", {"status": "ok", "created_or_updated": 0, "pruned": 0})

        body = self._body(seeded_app)
        for copy in self._BAND_COPY:
            assert copy not in body
        assert "/admin/semantic-layer" in body


class TestWizardRegisterPayloadContract:
    """The wizard's register payload must send the BARE in-bucket name.

    The pre-fix wizard sent the full Keboola table id (`bucket.table`) as
    `source_table`; combined with the separate `bucket` field, the sync path
    re-composed `bucket.bucket.table` — every wizard-registered table then
    failed to materialize (doubled prefix → nonexistent table id upstream)
    and the catalog preview showed "not found". Text-assertion contract on
    the template so a future edit can't silently regress the payload.
    """

    @staticmethod
    def _template_text():
        return _ds_page_source.page_source()

    def test_register_payload_uses_bare_table_name(self):
        tpl = self._template_text()
        assert 'data-table-bare="${_esc(bare)}"' in tpl
        assert "cb.dataset.tableBare || cb.dataset.tableName" in tpl
        # The regression: full table id sent as source_table.
        assert "source_table: cb.dataset.tableId" not in tpl

    def test_keboola_rows_carry_a_per_row_mode_select(self):
        """The Keboola picker must offer live vs materialized per row.

        The pre-fix wizard hardcoded `query_mode: "materialized"` for every
        Keboola row, so live (`remote`) Keboola tables were API-only even
        though the backend accepts them. The payload must read the row's
        select.

        Which mode a row STARTS on is the renderer's `defaultMode` argument
        (default `_DEFAULT_TABLE_MODE`), asserted by running the renderer in
        `tests/test_add_data_wizard_defaults.py`.
        """
        tpl = self._template_text()
        # The per-row control, rendered inside the bucket-browser row…
        picker_row = tpl.split('data-table-bare="${_esc(bare)}"', 1)[1].split("ds-bucket-group", 1)[0]
        assert "data-kb-mode" in picker_row
        assert "_MODE_OPTIONS.map(" in picker_row
        # …and the payload reads it, keeping the old behavior as fallback for
        # a surface that renders no select at all.
        assert 'query_mode: modeSel ? modeSel.value : "materialized"' in tpl
        # The regression: the mode hardcoded in the KEBOOLA register payload
        # specifically — scoped to that one `fetch` body (not the whole
        # template) since TCRD-277 gave Databricks' OWN manual-rows payload
        # a legitimately hardcoded `query_mode: "materialized"` (that source
        # type has no live/materialized picker at all yet, unlike Keboola's
        # per-row select asserted above).
        kb_start = tpl.index("source_table: cb.dataset.tableBare || cb.dataset.tableName")
        keboola_payload = tpl[kb_start : kb_start + 400]
        assert 'query_mode: "materialized",' not in keboola_payload

    def test_keboola_picker_reads_registered_unverified_off_the_response(self):
        """TCRD-277 item 2: this bucket picker is the surface an admin
        actually hits the ticket's own Keboola-shaped defect on (a fresh
        instance registering a keboola table with no keboola connection
        configured) — it must read the response body's `status` and render
        a distinct badge, not silently fall through to the verified
        "✓ registered" style for every 2xx."""
        tpl = self._template_text()
        success = tpl[tpl.index("if (r.ok || r.status === 201) {") :]
        success = success[: success.index("} else if (r.status === 409)")]
        assert "r.json()" in success
        assert 'rb.status === "registered_unverified"' in success
        assert "ds-table-status warn" in success or '"warn"' in success

    def test_scoped_token_note_wired(self):
        """Bucket-scoped tokens get a partial listing — the picker must say so."""
        tpl = self._template_text()
        assert 'data.scope === "token_buckets"' in tpl
        assert "ds-scope-note" in tpl

    def test_group_cache_holds_only_a_successful_load(self):
        """A failed group fetch must not be remembered as the group list.

        `_loadGroups()` short-circuits on `if (_groupsCache) return _groupsCache`
        and `[]` is truthy, so caching the empty fallback turned one transient
        failure into a permanently blank "Grant all to group" picker — every
        later grant answered "Pick a group first" until a full page reload.
        The failure paths must return `[]` without writing the cache.
        """
        tpl = self._template_text()
        body = tpl.split("async function _loadGroups()", 1)[1].split("async function _fillGrantPickers", 1)[0]
        # The regression: the fallback was cached on a non-OK response / throw.
        assert "_groupsCache = []" not in body
        # Exactly one write, and only on the success branch.
        assert body.count("_groupsCache =") == 1
        assert "if (r.ok) _groupsCache" in body
        # Both failure paths hand back an uncached empty list.
        assert body.count("return [];") == 2


class TestAddDataWizard:
    """The 4-step Add-data flow (connect → choose tables → bundle → share) —
    the redesign's one path from "nothing connected" to "data in someone's
    hands" (spec §3.6–3.8), grown out of the two-step Add-Keboola-project
    modal without dropping any of its behavior.

    The flow itself is client JS over endpoints that carry their own suites
    (source-connections, register-table, data-packages, grants); what this
    class pins is the SERVED SCAFFOLDING — the pieces whose silent absence
    would degrade the wizard back to the old two steps without failing
    anything else."""

    def _page(self, seeded_app) -> str:
        # Perf follow-up (2026-09-03): most of this page's JS moved into
        # extracted static files, so a real HTTP GET's `.text` alone no
        # longer carries it — see tests/_admin_data_sources_source.py.
        from tests._admin_data_sources_source import fetch_admin_data_sources_page

        return fetch_admin_data_sources_page(seeded_app)

    def test_the_four_steps_are_declared(self, seeded_app):
        body = self._page(seeded_app)
        for pane in (
            "ds-wizard-step-connect",
            "ds-wizard-step-tables",
            "ds-wizard-step-bundle",
            "ds-wizard-step-share",
        ):
            assert pane in body
        # The steps strip names them in flow order. It is the SHARED drawer's
        # strip now (`css/drawer.css`) rather than a page-local `.ds-wsteps` —
        # same four steps, same order, one sheet with the group drawer.
        strip = body.split('class="ds-drawer__steps"', 1)[1].split("</div>", 1)[0]
        for label in ("Connect", "Choose tables", "Bundle", "Share"):
            assert label in strip

    def test_the_table_picker_collapses_and_selects_by_bucket(self, seeded_app):
        """A real project lists dozens of buckets and hundreds of tables. The
        picker's unit of navigation is the bucket — closed by default, with
        its own tri-state checkbox as the bulk gesture — and the per-table
        checkboxes stay for the granular case. Pinning the renderer's
        contract, since the picker itself is built client-side."""
        body = self._page(seeded_app)
        # Bucket chrome: a toggle that reports its own expanded state, a
        # bucket-level checkbox, and the per-bucket selected/total read-out.
        for marker in (
            "ds-bucket-toggle",
            "ds-bucket-check",
            "data-bucket-group",
            "data-bucket-meta",
            'aria-expanded="${openByDefault}"',
        ):
            assert marker in body, marker
        # Closed unless the project has exactly one bucket, where there is
        # nothing to choose between.
        assert "const openByDefault = buckets.length === 1;" in body
        # Granular selection is untouched.
        assert "ds-table-checkbox" in body
        # Scale controls: filter, bulk select/clear, expand-all, and a count
        # that is over the WHOLE picker rather than over what the filter shows.
        for marker in (
            "data-picker-search",
            "data-picker-all",
            "data-picker-none",
            "data-picker-expand",
            "data-picker-count",
            "hidden by the filter",
        ):
            assert marker in body, marker

    def test_the_semantic_opt_ins_link_the_source_to_the_connection(self, seeded_app):
        """`config: {}` is what the created semantic source carries — the
        adapters resolve their own credentials — but it must carry the
        `connection_id` link, or the cross-domain coverage report credits the
        source to nobody and scores a working semantic layer as missing
        (src/semantic/coverage.py::_native_semantic_status)."""
        body = self._page(seeded_app)
        assert "async function _connectSemanticSource(adapter, label, connectionId)" in body
        assert "connection_id: connectionId" in body
        # Both opt-ins pass the row the wizard just saved.
        assert '_connectSemanticSource("snowflake_semantic", "Snowflake semantics", _sfConnId)' in body
        assert '_connectSemanticSource("databricks_metric_views", "Databricks semantics", _dbxConnId)' in body

    def test_a_failed_databricks_semantic_optin_is_reported_not_swallowed(self, seeded_app):
        """The Databricks branch closes the wizard and navigates away, so a
        discarded failure left a checked box, no error and no semantic layer
        indistinguishable from success. On failure it stays put and says so."""
        body = self._page(seeded_app)
        assert "Databricks connection saved." in body
        assert "Continue to Tables" in body

    def test_bundle_and_share_write_through_the_canonical_apis(self, seeded_app):
        """The wizard must create real packages and real grants — the same
        rows /admin/data-packages and a group's Access tab edit — never a
        parallel store."""
        body = self._page(seeded_app)
        assert "/api/admin/data-packages" in body
        assert "/api/admin/grants" in body
        assert "/api/admin/groups" in body

    def test_add_deep_link_auto_opens(self, seeded_app):
        """The Overview's '+ Add data' lands on ?add=1 — the page script must
        read it, or the button silently becomes a plain nav link."""
        body = self._page(seeded_app)
        assert 'has("add")' in body

    def test_overview_carries_the_add_data_action(self, seeded_app):
        c = seeded_app["client"]
        hub = c.get(
            "/_legacy/admin",
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        ).text
        assert "/admin/data-sources?add=1" in hub


class TestAddDataConnectorPicker:
    """Step 1 opens on a connector picker (spec §3.7): Keboola and BigQuery
    are real flows; CSV and Jira are HONEST guidance — no CSV connector
    exists (files enter through Library Collections) and Jira is configured
    instance-side + webhook. Only step 1 varies by source; Bundle and Share
    are shared."""

    def _page(self, seeded_app) -> str:
        # Perf follow-up (2026-09-03): most of this page's JS moved into
        # extracted static files, so a real HTTP GET's `.text` alone no
        # longer carries it — see tests/_admin_data_sources_source.py.
        from tests._admin_data_sources_source import fetch_admin_data_sources_page

        return fetch_admin_data_sources_page(seeded_app)

    def test_bigquery_reads_the_real_credential_status(self, seeded_app):
        """BQ credentials are the instance service account — the wizard must
        consult /api/admin/datasource-secrets and route to Instance secrets,
        never grow its own credential field."""
        body = self._page(seeded_app)
        assert "/api/admin/datasource-secrets" in body
        assert "BIGQUERY_SERVICE_ACCOUNT_JSON" in body
        assert "/admin/datasource-credentials" in body

    def test_bigquery_registers_live_queries_and_defers_depth(self, seeded_app):
        """The wizard registers `remote` rows; saved queries / partitioning
        keep their full editor on /admin/tables — stated, not dropped."""
        body = self._page(seeded_app)
        assert '"remote"' in body.split("_registerBqRows", 1)[1].split("async function", 1)[0]
        assert "/admin/tables" in body


class TestSourcePipelineStrip:
    """The per-source pipeline strip — connected → synced → semantic →
    feeding whom, on one card (spec §3.7).

    Its whole value is that each cell is TRUE and actionable, so that is
    what these pin: the shape is per-connector (no semantic cell where there
    is no Metastore), a cell degrades rather than lying, and unattributable
    legacy rows are named as unlinked instead of reported as "no tables yet"
    — the misreading that made an eleven-table instance look empty.
    """

    def test_strip_is_computed_per_connection(self, seeded_app):
        import uuid

        from app.web.router import _source_pipelines
        from src.repositories import source_connections_repo

        conn_id = f"probe-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"Pipeline Probe {conn_id[-4:]}",
            source_type="keboola",
            config={"stack_url": "https://connection.keboola.com"},
        )
        try:
            strips = _source_pipelines()
            assert conn_id in strips
            cells = strips[conn_id]
            assert set(cells) == {"tables", "sync", "semantic", "feeds"}
            # Nothing registered or granted yet — every cell says so rather
            # than guessing.
            assert cells["tables"]["count"] == 0
            assert cells["sync"]["last_sync"] is None
            assert cells["semantic"]["token"] is False
            assert cells["feeds"]["packages"] == 0
        finally:
            source_connections_repo().delete(conn_id)

    def test_bigquery_source_has_no_semantic_cell(self, seeded_app):
        """The strip is per-connector: the Metastore is a Keboola API, so a
        BigQuery source must not render a semantic cell at all (rather than
        an empty or misleading one)."""
        import uuid

        from app.web.router import _source_pipelines
        from src.repositories import source_connections_repo

        conn_id = f"bqprobe-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"BQ Probe {conn_id[-4:]}",
            source_type="bigquery",
            config={"project_id": "acme-warehouse"},
        )
        try:
            cells = _source_pipelines()[conn_id]
            assert "semantic" not in cells
            assert {"tables", "sync", "feeds"}.issubset(cells)
        finally:
            source_connections_repo().delete(conn_id)

    def test_a_registered_table_is_attributed_to_its_connection(self, seeded_app):
        import uuid

        from app.web.router import _source_pipelines
        from src.repositories import source_connections_repo, table_registry_repo

        conn_id = f"attrprobe-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"Attributed Probe {conn_id[-4:]}",
            source_type="keboola",
            config={"stack_url": "https://connection.keboola.com"},
        )
        tid = f"strip-{uuid.uuid4().hex[:6]}"
        table_registry_repo().register(
            id=tid,
            name=f"strip_table_{tid[-6:]}",
            source_type="keboola",
            bucket="in.c-test",
            source_table="strip",
            query_mode="local",
            connection_id=conn_id,
        )
        try:
            cells = _source_pipelines()[conn_id]
            assert cells["tables"]["count"] == 1
            assert cells["tables"]["basis"] == "connection"
            # Registered but in no package — the end of the chain says so.
            assert cells["feeds"]["packages"] == 0
        finally:
            table_registry_repo().unregister(tid)
            source_connections_repo().delete(conn_id)

    def test_semantic_cell_counts_the_post_cutover_source_too(self, seeded_app):
        """The flat-table cutover changed the Keboola sync's written `source`
        from `keboola_semantic_layer` to `keboola_metastore`
        (`src/semantic/keboola_sources.py`). The strip's `semantic` cell must
        count a `keboola_metastore` row exactly like a legacy one — matching
        only the retired literal would show 0 on an upgraded instance that
        has already synced."""
        import uuid

        from app.web.router import _source_pipelines
        from src.repositories import glossary_repo, metric_repo, source_connections_repo

        conn_id = f"semprobe-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"Semantic Probe {conn_id[-4:]}",
            source_type="keboola",
            config={"stack_url": "https://connection.keboola.com"},
        )
        metric_repo().create(
            id=f"keboola_metastore/{conn_id}/core/mrr",
            name="mrr",
            display_name="MRR",
            category="core",
            sql="SELECT 1",
            source="keboola_metastore",
            source_ref=conn_id,
        )
        glossary_repo().create(
            id=f"keboola_metastore/{conn_id}/core/mrr",
            term="MRR",
            definition="…",
            source="keboola_metastore",
            source_ref=conn_id,
        )
        try:
            cells = _source_pipelines()[conn_id]
            assert cells["semantic"]["metrics"] == 1
            assert cells["semantic"]["terms"] == 1
        finally:
            source_connections_repo().delete(conn_id)

    def test_the_page_serves_the_strip_data(self, seeded_app):
        body = fetch_admin_data_sources_page(seeded_app)
        assert "SOURCE_PIPELINES" in body
        assert "_pipelineStripHtml" in body
        # Each cell routes to the page owning that stage.
        for href in ("/admin/tables", "/admin/sync", "/admin/semantic-layer", "/admin/data-packages"):
            assert href in body


class TestSemanticLayerCellNoTokenAction:
    """A13 (#1707): "Token not set" used to link to /admin/semantic-layer —
    the page renders fine, but has no token field; the token is set on the
    card itself. The actual fix — Actions → Semantic-layer token — lives on
    the same card, so a STORED connection's not-set cell must call
    `toggleMasterToken` directly instead of navigating to a page that cannot
    help. Once a token IS set, the cell keeps linking to the health page —
    and so does a DERIVED card's cell regardless of token state, since a
    derived row (no stored connection) carries no `toggleMasterToken` widget
    at all (`_masterTokenFactHtml` is never rendered for it — see
    `TestMasterTokenCardTooltip.test_a_derived_card_has_no_master_token_widget`);
    calling it there would dereference a DOM element that does not exist.
    Executed for real via `node` against a seeded `SOURCE_PIPELINES` fixture
    (same pattern as `TestSharePointSourceCardRendering`)."""

    @staticmethod
    def _extract_function(tpl: str, signature: str) -> str:
        start = tpl.index(signature)
        depth = 0
        started = False
        for i in range(start, len(tpl)):
            ch = tpl[i]
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    return tpl[start : i + 1]
        raise AssertionError(f"unbalanced braces extracting {signature!r}")

    def _run(self, *, token_set: bool, derived: bool = False) -> str:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fn = self._extract_function(tpl, "function _pipelineStripHtml(row) {")
        pipeline = {
            "tables": {"count": 5},
            "sync": {},
            "semantic": {"token": token_set, "metrics": 2 if token_set else 0, "terms": 3 if token_set else 0},
            "feeds": {"packages": 1, "people": 3},
        }
        row = {"id": "kbc-conn-1", "source_type": "keboola", "derived": derived}
        script = f"""
function _esc(s) {{ return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }}
const SOURCE_PIPELINES = {{ "kbc-conn-1": {json.dumps(pipeline)} }};

{fn}

console.log(_pipelineStripHtml({json.dumps(row)}));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc.stdout

    def test_no_token_cell_calls_toggle_master_token_not_the_health_page(self):
        html = self._run(token_set=False)
        assert "Token not set" in html
        assert "toggleMasterToken('kbc-conn-1')" in html
        assert 'href="/admin/semantic-layer"' not in html

    def test_token_set_cell_keeps_the_health_page_link(self):
        html = self._run(token_set=True)
        assert 'href="/admin/semantic-layer"' in html
        assert "toggleMasterToken" not in html

    def test_derived_no_token_cell_keeps_the_base_link_not_toggle_master_token(self):
        """The blocking regression this guards: a derived card has no
        `ds-master-row-*` element for `toggleMasterToken` to find, so wiring
        it there would `TypeError` on click (`row.classList` on `null`) the
        moment the pipeline strip renders for the common case of an
        instance-credentialed Keboola source with no managed connection yet."""
        html = self._run(token_set=False, derived=True)
        assert "Token not set" in html
        assert "toggleMasterToken" not in html
        assert 'href="/admin/semantic-layer"' in html


class TestSourcesIsEveryConnector:
    """Sources means every source.

    The page used to say "Keboola projects", offer "+ Add Keboola project",
    and fetch `?source_type=keboola` — while the drawer behind that button
    registered BigQuery, CSV and Jira tables that then appeared nowhere on
    it. Three surfaces disagreeing about what a source is, on the page whose
    whole job is to teach that model. These pin the fix from both ends: the
    server synthesizes a card for a connector that keeps no connection row,
    and the client asks for every type rather than one.
    """

    def test_a_connector_with_no_connection_row_still_gets_a_card(self, seeded_app):
        """A registered BigQuery table means a BigQuery source exists, whether
        or not anything wrote a `source_connections` row for it."""
        import uuid

        from app.web.router import _source_inventory
        from src.repositories import table_registry_repo

        tid = f"bqderived-{uuid.uuid4().hex[:6]}"
        table_registry_repo().register(
            id=tid,
            name=f"bq_derived_{tid[-6:]}",
            source_type="bigquery",
            bucket="analytics",
            source_table="derived",
            query_mode="remote",
        )
        try:
            inv = _source_inventory()
            card = next((d for d in inv["derived"] if d["source_type"] == "bigquery"), None)
            assert card is not None, "a registered BigQuery table must surface a BigQuery card"
            assert card["derived"] is True
            # It says where it is REALLY managed rather than offering controls
            # this page does not own.
            assert card["settings_href"] == "/admin/datasource-credentials"
            # And its tables are attributed to it, not reported as orphans.
            assert inv["pipelines"][card["id"]]["tables"]["count"] >= 1
        finally:
            table_registry_repo().unregister(tid)

    def test_a_derived_cards_strip_is_its_own_connectors(self, seeded_app):
        """Per-connector cells, not a fixed four: BigQuery is queried live, so
        "never synced" is its permanent and useless state — it carries the cost
        guard instead, and never a semantic cell."""
        import uuid

        from app.web.router import _source_inventory
        from src.repositories import table_registry_repo

        tid = f"bqcost-{uuid.uuid4().hex[:6]}"
        table_registry_repo().register(
            id=tid,
            name=f"bq_cost_{tid[-6:]}",
            source_type="bigquery",
            bucket="analytics",
            source_table="cost",
            query_mode="remote",
        )
        try:
            inv = _source_inventory()
            card = next(d for d in inv["derived"] if d["source_type"] == "bigquery")
            cells = inv["pipelines"][card["id"]]
            assert "cost" in cells and "semantic" not in cells
            # The caps are read from live config and rendered as the operator
            # wrote them, so a raised cap shows the raised number.
            assert cells["cost"]["scan"].endswith("GiB")
            assert cells["cost"]["materialize"].endswith("GiB")
        finally:
            table_registry_repo().unregister(tid)

    def test_a_real_connection_of_that_type_owns_the_card_instead(self, seeded_app):
        """A derived card is a fallback, not a duplicate — a stored BigQuery
        connection means the page must show that one and not both."""
        import uuid

        from app.web.router import _source_inventory
        from src.repositories import source_connections_repo

        conn_id = f"bqreal-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"BQ Real {conn_id[-4:]}",
            source_type="bigquery",
            config={"project_id": "acme-warehouse"},
        )
        try:
            inv = _source_inventory()
            assert conn_id in inv["pipelines"]
            assert not [d for d in inv["derived"] if d["source_type"] == "bigquery"]
        finally:
            source_connections_repo().delete(conn_id)

    def test_the_page_asks_for_every_source_type(self, seeded_app):
        body = fetch_admin_data_sources_page(seeded_app)
        # The Keboola-only filter is gone, and the derived cards ride along.
        assert "source_type=keboola" not in body
        assert "DERIVED_SOURCES" in body
        # One heading, one CTA, both connector-agnostic.
        assert "Connected sources" in body
        assert "+ Add source" in body
        assert "Keboola projects" not in body


class TestKeboolaImportAsManagedConnection:
    """The derived Keboola card's one-click fix for the two-hop detour: card
    -> "Open" -> server-config -> back to "+ Add source" before an admin
    could actually browse and register tables. "Import as managed
    connection" posts the instance-level credential straight to
    `POST /api/admin/source-connections`, so the card flips to a real,
    fully-interactive connection in place.

    A prior adversarial review flagged the string-substring tests below as
    unable to catch a regression that keeps the literal text but breaks the
    actual behavior — the node-executed `TestImportKeboolaConnectionBehavior`
    class exercises the real function against a mocked `fetch` instead.
    """

    @staticmethod
    def _template_text() -> str:
        return _ds_page_source.page_source()

    def test_button_only_renders_for_the_keboola_derived_card(self):
        tpl = self._template_text()
        # Gated on a working credential, not merely a configured stack_url —
        # a stack_url with no token anywhere has nothing to import.
        assert 'row.source_type === "keboola" && row.stack_url && row.credentialed && row.token_env_allowlisted' in tpl
        assert "importKeboolaConnection('${id}')" in tpl
        # Scoped to Keboola only — the other derived connectors keep their
        # plain "Open" action untouched.
        facts_block = tpl.split("const facts = row.derived", 1)[1].split(": `", 1)[0]
        assert facts_block.count("importKeboolaConnection") == 1


class TestImportKeboolaConnectionBehavior:
    """`importKeboolaConnection()` executed for real via `node` against a
    mocked `fetch`/`showToast`/`loadConnections` — not just string-matched
    against the template source. A future edit could keep every literal
    string above intact while breaking the guard, the request body, or the
    response handling, and none of those tests would notice; these would.
    """

    @staticmethod
    def _extract_function(tpl: str, signature: str) -> str:
        """The function's exact source, found by brace-matching from
        `signature` rather than by looking for the NEXT declaration (which
        broke once a plain, non-`async` function could follow)."""
        start = tpl.index(signature)
        depth = 0
        started = False
        for i in range(start, len(tpl)):
            ch = tpl[i]
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    return tpl[start : i + 1]
        raise AssertionError(f"unbalanced braces extracting {signature!r}")

    def _run(self, *, row: dict, fetch_ok: bool, fetch_status: int, response_json: dict) -> dict:
        """Runs `importKeboolaConnection('derived:keboola')` under node with
        a stubbed `fetch`, `showToast`, and `loadConnections`, and returns
        what happened: the request actually sent (or `None`), every toast
        call, how many times the list was reloaded, and the resulting
        `DERIVED_SOURCES` length."""
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fn = self._extract_function(tpl, "async function importKeboolaConnection(id) {")

        script = f"""
{fn}

const API_CONNECTIONS = "/api/admin/source-connections";
let _connections = [{json.dumps(row)}];
let DERIVED_SOURCES = [{json.dumps(row)}];
const toasts = [];
function showToast(msg, ok) {{ toasts.push([msg, ok]); }}
let loadCalls = 0;
async function loadConnections() {{ loadCalls++; }}
let refreshCalls = 0;
async function refreshSourcePipelines() {{ refreshCalls++; return true; }}
let sentRequest = null;
global.fetch = async (url, opts) => {{
  sentRequest = {{ url, opts }};
  return {{
    ok: {str(fetch_ok).lower()},
    status: {fetch_status},
    json: async () => ({json.dumps(response_json)}),
  }};
}};

(async () => {{
  await importKeboolaConnection("derived:keboola");
  console.log(JSON.stringify({{
    body: sentRequest ? JSON.parse(sentRequest.opts.body) : null,
    url: sentRequest ? sentRequest.url : null,
    toasts,
    loadCalls,
    refreshCalls,
    derivedSourcesLength: DERIVED_SOURCES.length,
  }}));
}})();
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    def test_the_guard_refuses_to_request_when_not_credentialed(self):
        """A stale render (or a race with a background refresh) must not let
        the click through to a POST that would create a connection with
        nothing to actually reach Keboola with."""
        result = self._run(
            row={
                "id": "derived:keboola",
                "source_type": "keboola",
                "stack_url": "https://connection.keboola.com",
                "token_env": "KEBOOLA_STORAGE_TOKEN",
                "credentialed": False,
            },
            fetch_ok=True,
            fetch_status=201,
            response_json={"id": "new-conn"},
        )
        assert result["body"] is None, "no request should have been sent"
        assert result["loadCalls"] == 0
        assert result["toasts"], "the admin must be told why nothing happened"
        assert result["toasts"][0][1] is False

    def test_the_guard_refuses_to_request_when_token_env_is_not_allowlisted(self):
        """Devin Review: `create_connection` rejects an unallowlisted
        `token_env` before anything else — a credentialed card whose
        configured `token_env` isn't on the remote-attach allowlist would
        otherwise dead-end at a 400 despite looking ready to import."""
        result = self._run(
            row={
                "id": "derived:keboola",
                "source_type": "keboola",
                "stack_url": "https://connection.keboola.com",
                "token_env": "SOME_UNALLOWLISTED_NAME",
                "credentialed": True,
                "token_env_allowlisted": False,
            },
            fetch_ok=True,
            fetch_status=201,
            response_json={"id": "new-conn"},
        )
        assert result["body"] is None, "no request should have been sent"
        assert result["loadCalls"] == 0
        assert result["toasts"], "the admin must be told why nothing happened"
        assert result["toasts"][0][1] is False

    def test_a_successful_import_posts_the_seeding_flag_and_toasts_ok(self):
        result = self._run(
            row={
                "id": "derived:keboola",
                "source_type": "keboola",
                "stack_url": "https://connection.keboola.com",
                "token_env": "KEBOOLA_STORAGE_TOKEN",
                "credentialed": True,
                "token_env_allowlisted": True,
            },
            fetch_ok=True,
            fetch_status=201,
            response_json={"id": "new-conn", "has_secret": True, "token_seeded": True},
        )
        assert result["url"] == "/api/admin/source-connections"
        assert result["body"] == {
            "name": "Keboola",
            "source_type": "keboola",
            "config": {"stack_url": "https://connection.keboola.com"},
            "token_env": "KEBOOLA_STORAGE_TOKEN",
            "seed_from_instance_credentials": True,
        }
        assert result["toasts"] == [["Keboola imported as a managed connection.", True]]
        assert result["loadCalls"] == 1
        # The new connection has no entry in the strip snapshot this page was
        # rendered from, so its card would draw with no pipeline strip at all
        # until a reload.
        assert result["refreshCalls"] == 1
        # The stale derived entry is dropped before the reload.
        assert result["derivedSourcesLength"] == 0

    def test_a_seed_failure_still_creates_the_connection_but_toasts_honestly(self):
        """The server created the row but could not verify the vault-sourced
        token (e.g. it was stale). Success-looking silence here is exactly
        what the review flagged: the admin would only find out on the next
        failed sync."""
        result = self._run(
            row={
                "id": "derived:keboola",
                "source_type": "keboola",
                "stack_url": "https://connection.keboola.com",
                "token_env": "KEBOOLA_STORAGE_TOKEN",
                "credentialed": True,
                "token_env_allowlisted": True,
            },
            fetch_ok=True,
            fetch_status=201,
            response_json={
                "id": "new-conn",
                "has_secret": False,
                "token_seeded": False,
                "token_seed_error": "storage_api_error: token invalid",
            },
        )
        assert result["toasts"] == [
            [
                "Connection created, but the stored credential couldn't be verified — "
                "use Rotate to add a working token.",
                False,
            ]
        ]
        # The connection still exists server-side, so the list still refreshes.
        assert result["loadCalls"] == 1


class TestKeboolaBulkPickerRenameSuggestion:
    """Bug: bulk Keboola registration 422s on hyphenated names (Shopify
    exports especially) with no way to fix them in the picker — the
    rejection itself is correct, tested, intentional server policy
    (test_register_table_rejects_hyphen_in_name); the gap is the UI giving no
    way to retype before submitting."""

    @staticmethod
    def _template_text() -> str:
        return _ds_page_source.page_source()

    def test_picker_renders_an_editable_input_only_for_names_that_would_fail(self):
        tpl = self._template_text()
        assert "const needsRename = !_wouldPassRegisterCheck(t.name);" in tpl
        assert "ds-table-name-input" in tpl
        assert "_suggestTableName(t.name)" in tpl

    def test_register_payload_and_bookkeeping_use_the_effective_name(self):
        tpl = self._template_text()
        fn = tpl.split("async function registerSelected(connId, errElId) {", 1)[1].split("\n/* ── Wizard:", 1)[0]
        assert 'const nameInput = rowEl.querySelector(".ds-table-name-input");' in fn
        assert (
            "const effectiveName = nameInput ? (nameInput.value.trim() || cb.dataset.tableName) : cb.dataset.tableName;"
            in fn
        )
        assert "name: effectiveName," in fn
        # Both bookkeeping call sites (success + already-registered 409) key
        # off the effective name, not the raw Keboola name.
        assert fn.count('id: effectiveName.trim().toLowerCase().replace(/ /g, "_"),') == 2
        assert fn.count("name: effectiveName,\n") >= 2
        # The regression: the raw name sent straight through.
        assert "name: cb.dataset.tableName," not in fn

    def test_source_table_still_targets_the_real_keboola_table(self):
        """A renamed registry `name` must never change what the sync path
        reads FROM Keboola — `bucket` / `source_table` stay pinned to the
        checkbox's own `data-bucket` / `data-table-bare`."""
        tpl = self._template_text()
        fn = tpl.split("async function registerSelected(connId, errElId) {", 1)[1].split("\n/* ── Wizard:", 1)[0]
        assert "bucket: cb.dataset.bucket," in fn
        assert "source_table: cb.dataset.tableBare || cb.dataset.tableName," in fn

    def test_sanitizer_matches_the_server_and_suggests_a_valid_identifier(self):
        """Executed for real via node (not just string-matched against the
        template), so a future edit that silently changes the mirror's
        behavior fails here rather than only in production."""
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = self._template_text()

        def _extract(fn_name: str) -> str:
            start = tpl.index(f"function {fn_name}(")
            end = tpl.index("\n}\n", start) + len("\n}\n")
            return tpl[start:end]

        script = (
            _extract("_wouldPassRegisterCheck")
            + "\n"
            + _extract("_suggestTableName")
            + """
const assert = require("assert");
// Mirrors register_table's own accepted/rejected cases.
assert.strictEqual(_wouldPassRegisterCheck("inventory-items"), false);
assert.strictEqual(_wouldPassRegisterCheck("crm-contact"), false);
assert.strictEqual(_wouldPassRegisterCheck("orders"), true);
assert.strictEqual(_wouldPassRegisterCheck("Order Line"), true);
// The picker's suggestion for the exact names from the bug report.
assert.strictEqual(_suggestTableName("inventory-items"), "inventory_items");
assert.strictEqual(_suggestTableName("inventory-levels"), "inventory_levels");
assert.strictEqual(_suggestTableName("line-item"), "line_item");
assert.strictEqual(_suggestTableName("product-images"), "product_images");
// A digit-leading name must not suggest an identifier that itself starts
// with a digit — the server's check requires a leading letter/underscore.
assert.strictEqual(_suggestTableName("2024-orders"), "_2024_orders");
assert.strictEqual(_wouldPassRegisterCheck("2024-orders"), false);
assert.strictEqual(_wouldPassRegisterCheck(_suggestTableName("2024-orders")), true);
console.log("OK");
"""
        )
        with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            import pytest

            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr


class TestSourceCardHierarchy:
    """The card ranks its contents instead of stacking five equal bands.

    Head (identity + one status word + the verbs) → strip → a settings body
    that is CLOSED. These pin the two properties that make that safe: the
    status word is a fold over the strip rather than a sixth fact, and every
    control the old action strip carried is still reachable.
    """

    def test_the_status_word_folds_the_strip(self, seeded_app):
        body = fetch_admin_data_sources_page(seeded_app)
        assert "_sourceHealth" in body
        for state in ("Healthy", "No tables yet", "Reaches nobody", "failing sync"):
            assert state in body
        # An absent semantic-layer token must NOT reach the card-level verdict:
        # it is opt-in, and an off feature is not a broken source.
        health = body[body.index("function _sourceHealth") : body.index("function _sourceSubtitle")]
        assert "semantic" not in health

    def test_an_empty_source_offers_the_verb_not_a_dead_link(self, seeded_app):
        """A source with nothing registered must not point at /admin/tables —
        the list of tables that already exist is the one page that cannot fix
        an empty source. The cell becomes the action instead, which is also
        where the card's primary verb stays one click away."""
        body = fetch_admin_data_sources_page(seeded_app)
        assert "Add the first tables" in body
        strip = body[body.index("function _pipelineStripHtml") : body.index("function _sourceHealth")]
        # A stored connection browses its own tables; a derived card has none
        # to browse, so it opens the wizard already on its connector.
        assert "toggleBrowse(" in strip
        assert "openWizard(" in strip

    def test_no_control_was_dropped_with_the_action_strip(self, seeded_app):
        body = fetch_admin_data_sources_page(seeded_app)
        for fn in (
            "testConn",
            "toggleBrowse",
            "toggleRotate",
            "toggleMasterToken",
            "toggleChatTools",
            "setDefaultConn",
            "unbindProject",
            "deleteConn",
        ):
            assert fn in body, f"{fn} lost its route into the UI"
        # Delete is separated and marked, never reachable by momentum from the
        # item above it.
        assert "apg-menu__item--danger" in body
        assert "apg-menu__sep" in body


class TestSnowflakeWizardCredentialNames:
    """D2.3: the wizard's Snowflake pane saves the connection (account/user/
    database/warehouse/role/auth_type) onto the SF `source_connections` row
    (`PUT`/`POST /api/admin/source-connections*`), not the
    `data_source.snowflake` server-config yaml overlay — a row is read live
    by every process, so there is no cross-process staleness left to warn
    about, and the credential is stored in the row's own vault slot by
    connection id rather than under a redaction-prone env-var name read back
    from `GET /api/admin/server-config`."""

    def _template(self):
        return _ds_page_source.page_source()

    def test_the_credential_is_stored_on_the_connection_not_a_named_env_var(self):
        """Every secret this form writes goes to a slot on the connection
        itself, by id — the password / private key to `kind="storage"`, and
        (since #2438) the key-pair passphrase to its own `kind="passphrase"`
        slot.

        The passphrase used to be the exception: it went to the ONE
        instance-global `SNOWFLAKE_PRIVATE_KEY_PASSPHRASE` named secret, so a
        second key-pair connection overwrote the first one's. Nothing on this
        form reaches the named-secret vault now, which is what the
        `datasource-secrets` assertion below holds."""
        src = self._template()
        save = src[src.index("async function _saveSnowflakeAndContinue") : src.index("function openWizard")]
        assert "/secret" in save
        assert 'kind: "storage"' in save or "kind: 'storage'" in save
        assert 'kind: "passphrase"' in save or "kind: 'passphrase'" in save
        assert save.count("datasource-secrets") == 0, "every secret on this form is per-connection now"


class TestDatabricksWizardCredentialAndRestartNotice:
    """D2.3: like the Snowflake pane above, the Databricks pane saves the
    connection (host/warehouse_id/catalog) onto the DBX `source_connections`
    row, not the `data_source.databricks` server-config yaml overlay, and
    stores the token in the row's own vault slot by connection id — a row is
    read live by every process, so the old `restart_required` notice (and
    the two-click "hold the wizard open" flow it justified) is gone.

    TCRD-277 item 3: the save used to close the wizard and navigate to
    /admin/tables the moment host/warehouse_id/token were saved, WITHOUT
    ever confirming the workspace was reachable, and without ever letting a
    Databricks admin reach steps 2-4 (table browse, bundle, share) every
    other source gets. A passing `POST .../test` probe now gates the
    advance to step 2 instead.

    Source-level assertions: this is inline template JS with no module
    boundary to import."""

    def _template(self):
        return _ds_page_source.page_source()

    def test_the_credential_badge_row_is_styled_like_its_siblings(self):
        """`.ds-dbxcred` was on the div and in no stylesheet rule, so the badge
        and its warning text stacked instead of aligning and the row collapsed
        to zero height while the async status load was in flight."""
        src = self._template()
        rule = next((ln for ln in src.splitlines() if ".ds-bqcred" in ln and "display: flex" in ln), "")
        assert rule, "the credential-status row rule is gone"
        assert ".ds-dbxcred" in rule, "the Databricks badge row is not styled like the BigQuery/Snowflake rows"

    def test_a_passing_probe_advances_to_step_two_instead_of_navigating_away(self):
        """TCRD-277 item 3: the save function itself, on a passing `/test`,
        must render the table-entry step rather than close the wizard and
        navigate to /admin/tables — sabotage this (restore the old
        `closeWizard(); window.location.href = "/admin/tables";` tail) and
        this is the test that catches it."""
        src = self._template()
        save = src[src.index("async function _saveDatabricksAndContinue") : src.index("function _renderDbxRowsEditor")]
        assert 'window.location.href = "/admin/tables"' not in save
        assert "closeWizard()" not in save
        assert "_setWizStep(2)" in save
        assert "_renderDbxRowsEditor(probe)" in save

    def test_a_passing_probe_is_the_gate_not_the_client_side_url_check_alone(self):
        """Item 1's whole point: the client-side host-string validation was
        never a substitute for actually contacting the workspace. The save
        function must call the connection's own `/test` endpoint and act on
        its `ok` field before advancing."""
        src = self._template()
        save = src[src.index("async function _saveDatabricksAndContinue") : src.index("function _renderDbxRowsEditor")]
        assert "/test`" in save
        assert "probe.ok" in save

    def test_a_failing_probe_keeps_the_wizard_on_step_one_with_the_reason(self):
        src = self._template()
        save = src[src.index("async function _saveDatabricksAndContinue") : src.index("function _renderDbxRowsEditor")]
        gate = save[save.index("if (!probe.ok)") :]
        gate = gate[: gate.index("\n    }")]
        assert "err.textContent" in gate
        assert "return;" in gate
        assert "_setWizStep" not in gate


class TestRegisterDbxRowsSchemaScopedNaming:
    """`_registerDbxRows` used to derive the registry id from the table name
    alone (`r.table`), so two rows with the same table name in different
    schemas collided on the second POST's derived id — and a 409 there was
    treated as unconditional success, silently re-bundling the FIRST
    schema's table under the second row's status. Fix mirrors
    `_registerSfRows`'s schema+table id derivation, and only counts a 409
    as "already registered" when the EXISTING registry row's own
    bucket/source_table/connection_id agree with this row's.

    Executed for real via `node` (idiom: `tests/test_admin_data_sources_
    sharepoint_wizard.py`), not just string-matched, so a future edit that
    keeps the comparison's literal field names while breaking the actual
    logic still fails this.
    """

    @staticmethod
    def _extract_function(tpl: str, signature: str) -> str:
        return TestSharePointSourceCardRendering._extract_function(tpl, signature)

    def _run(self, rows, *, registry=None, post_status=None, conn_id="conn-1") -> dict:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fn = self._extract_function(tpl, "async function _registerDbxRows() {")
        script = f"""
const API_REGISTER_TABLE = "/api/admin/register-table";
let _dbxConnId = {json.dumps(conn_id)};
global.refreshSourcePipelines = async () => {{}};

function elFactory(id) {{
  return {{ id, textContent: "", className: "" }};
}}

const ROWS = {json.dumps(rows)};
const rowEls = ROWS.map((r, i) => {{
  const schemaInput = {{ value: r.schema }};
  const tableInput = {{ value: r.table }};
  const statusEl = elFactory("status-" + i);
  return {{
    querySelector(sel) {{
      if (sel === "[data-dbx-schema]") return schemaInput;
      if (sel === "[data-dbx-table]") return tableInput;
      if (sel === ".ds-table-status") return statusEl;
      return null;
    }},
    _statusEl: statusEl,
  }};
}});
const errEl = elFactory("ds-dbx-rows-error");
const document = {{
  querySelectorAll(sel) {{ return sel === "#ds-dbxrows .ds-dbxrow" ? rowEls : []; }},
  getElementById(id) {{ return id === "ds-dbx-rows-error" ? errEl : elFactory(id); }},
}};

const REGISTRY = {json.dumps(registry or [])};
const POST_STATUS = {json.dumps(post_status or {})};
const fetchCalls = [];
global.fetch = async (url, opts) => {{
  fetchCalls.push({{ url, opts }});
  if (url === "/api/admin/registry") return {{ ok: true, json: async () => ({{ tables: REGISTRY, count: REGISTRY.length }}) }};
  if (url === API_REGISTER_TABLE) {{
    const body = JSON.parse(opts.body);
    const status = Object.prototype.hasOwnProperty.call(POST_STATUS, body.name) ? POST_STATUS[body.name] : 201;
    return {{ ok: status < 300, status, json: async () => ({{}}) }};
  }}
  return {{ ok: false, status: 500, json: async () => ({{}}) }};
}};

function _registerErrorText(b) {{ return (b && b.detail) || "error"; }}

{fn}

(async () => {{
  const result = await _registerDbxRows();
  console.log(JSON.stringify({{
    result,
    postCalls: fetchCalls
      .filter((c) => c.url === API_REGISTER_TABLE)
      .map((c) => JSON.parse(c.opts.body)),
    registryCalls: fetchCalls.filter((c) => c.url === "/api/admin/registry").length,
    statuses: rowEls.map((r) => ({{ text: r._statusEl.textContent, cls: r._statusEl.className }})),
  }}));
}})();
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    def test_same_table_name_two_schemas_registers_both_without_a_collision(self):
        """The direct regression case: "orders" exists in two schemas — the
        old table-only id would collide on the second POST; the schema-
        scoped id must not, so no 409/registry lookup happens at all."""
        out = self._run(
            [
                {"schema": "sales", "table": "orders"},
                {"schema": "marketing", "table": "orders"},
            ]
        )
        names = [c["name"] for c in out["postCalls"]]
        assert names == ["sales_orders", "marketing_orders"]
        assert out["result"]["failed"] == 0
        assert len(out["result"]["ok"]) == 2
        assert out["registryCalls"] == 0, "no id collision should occur, so no registry lookup is needed"
        for s in out["statuses"]:
            assert s["text"] == "✓ registered"

    def test_two_rows_naming_the_same_table_register_it_once(self):
        """Duplicate rows derive the same registry id: the first POST
        registers, the second comes back 409, and a MATCHING 409 counts as
        already-registered — so the same table id went to the bundle board
        twice. Deduplicated before posting, like the Snowflake editor."""
        out = self._run(
            [
                {"schema": "sales", "table": "orders"},
                {"schema": "sales", "table": "orders"},
                {"schema": "marketing", "table": "orders"},
            ]
        )
        names = [c["name"] for c in out["postCalls"]]
        assert names == ["sales_orders", "marketing_orders"], names
        ids = [entry["id"] for entry in out["result"]["ok"]]
        assert ids == ["sales_orders", "marketing_orders"], ids
        assert len(set(ids)) == len(ids), f"the bundle board received a duplicate table id: {ids}"
        assert out["result"]["failed"] == 0
        assert out["registryCalls"] == 0, "a deduplicated row never collides, so no 409 lookup is needed"
        # The dropped row says why instead of sitting blank.
        assert "same table as an earlier row" in out["statuses"][1]["text"], out["statuses"]

    def test_case_and_spacing_differences_still_count_as_the_same_table(self):
        out = self._run(
            [
                {"schema": "Sales", "table": "Orders"},
                {"schema": "sales", "table": "orders"},
            ]
        )
        assert len(out["postCalls"]) == 1, out["postCalls"]
        assert len(out["result"]["ok"]) == 1

    def test_409_with_matching_existing_row_is_treated_as_already_registered(self):
        out = self._run(
            [{"schema": "sales", "table": "orders"}],
            registry=[{"id": "sales_orders", "bucket": "sales", "source_table": "orders", "connection_id": "conn-1"}],
            post_status={"sales_orders": 409},
        )
        assert out["registryCalls"] == 1
        assert out["result"]["failed"] == 0
        assert len(out["result"]["ok"]) == 1
        assert out["statuses"][0]["text"] == "already registered"
        assert out["statuses"][0]["cls"] == "ds-table-status ok"

    def test_409_with_mismatched_existing_row_surfaces_as_a_row_error(self):
        """The existing registry row under the same derived id points at a
        DIFFERENT schema/table/connection — a genuine conflict, not this
        row already being registered. Must fail the row, not silently
        succeed."""
        out = self._run(
            [{"schema": "sales", "table": "orders"}],
            registry=[
                {
                    "id": "sales_orders",
                    "bucket": "some_other_schema",
                    "source_table": "some_other_table",
                    "connection_id": "conn-2",
                }
            ],
            post_status={"sales_orders": 409},
        )
        assert out["result"]["failed"] == 1
        assert out["result"]["ok"] == []
        assert out["statuses"][0]["text"].startswith("✗")
        assert out["statuses"][0]["cls"] == "ds-table-status fail"


class TestSharePointSourceCard:
    """The file-source source card (`_sharepoint_pipeline_cell`, spec §13.2
    "Source card") — DuckDB-side coverage: graceful degrade when
    `graph_ingest_runs_repo()`/`graph_repo()` raise `RequiresPostgresBackend`
    (A3 ratchet — every fact-graph repo is PG-only), the certificate row
    (which needs no Postgres at all), and the "no connection yet" state.
    Counts/badges that genuinely need a live Postgres backend are covered in
    `tests/db_pg/test_graph_source_card_pg.py`.
    """

    def test_sharepoint_connection_degrades_gracefully_without_postgres(self, seeded_app):
        """No Postgres backend active -> every fact-graph repo raises
        `RequiresPostgresBackend` -> the cell still renders, with the
        PG-dependent numbers at their honest zero/empty rather than a 500
        for the whole page."""
        import uuid

        from app.web.router import _source_inventory
        from src.repositories import source_connections_repo

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={"tenant_id": "t1", "client_id": "c1"},
        )
        try:
            inv = _source_inventory(user={"id": "admin1", "email": "admin@test.com"})
            fs = inv["pipelines"][conn_id]["file_source"]
            assert fs["crawl"]["documents"] == 0
            assert fs["extract"] == {}
            # Never computed at page-render time at all (perf follow-up,
            # 2026-09-03) — served lazily by `GET .../facts-graph-counts`
            # instead, so this is `None` regardless of backend.
            assert fs["graph"] is None
            assert fs["last_run"] is None
            # `last_crawl` (issue #2595) reads `extraction_runs`, which is
            # PG-only under the A3 ratchet — on this backend it degrades to
            # `None` (the card falls back to the live status poll, which
            # answers its own typed 501 and stops) rather than 500ing the
            # whole page.
            assert fs["last_crawl"] is None
            assert fs["queue"] == {"items": 0}
            assert fs["identity"] == {
                "groups_matched": 0,
                "collections_no_group": 0,
                "collections_total": 0,
                "group_names": [],
            }
            assert fs["scopes_total"] == 0
        finally:
            source_connections_repo().delete(conn_id)

    def test_scopes_resolve_collection_name_and_no_group_warning_without_postgres(self, seeded_app):
        """`scopes` reuses `admin_sharepoint._scope_out`, which only touches
        the dual-backend `file_corpora`/`resource_grants` repos — no
        Postgres required, unlike the rest of this cell.

        Not part of the page fold any more (perf follow-up, 2026-09-03,
        second finding) — `_source_inventory` keeps only the cheap
        `scopes_total` count; the enriched rows this test pins now come
        exclusively from `GET .../scopes` (`admin_sharepoint.list_scopes`),
        fetched by the card on expand — same DuckDB-only requirement, since
        that route touches only `file_corpora`/`resource_grants` too.
        """
        import uuid

        from src.repositories import file_corpora_repo, source_connections_repo

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        slug = f"col-{uuid.uuid4().hex[:8]}"
        collection_id = file_corpora_repo().create(name="Contracts", slug=slug, description=None, created_by="admin1")
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={
                "tenant_id": "t1",
                "client_id": "c1",
                "scopes": [
                    {
                        "source_scope_id": "site1-drive1",
                        "display_path": "Site / Contracts",
                        "anonymize": False,
                        "collection_id": collection_id,
                    }
                ],
            },
        )
        try:
            from app.web.router import _source_inventory

            fs = _source_inventory()["pipelines"][conn_id]["file_source"]
            assert fs["scopes_total"] == 1

            from app.api.admin_sharepoint import list_scopes

            body = list_scopes(conn_id, user={"id": "admin1", "email": "admin@test.com"})
            assert len(body["items"]) == 1
            row = body["items"][0]
            assert row["source_scope_id"] == "site1-drive1"
            assert row["display_path"] == "Site / Contracts"
            assert row["collection"]["name"] == "Contracts"
            # No group ever granted on this collection -> the warning fires.
            assert row["no_group_warning"] is True
        finally:
            source_connections_repo().delete(conn_id)
            file_corpora_repo().soft_delete(collection_id)

    def test_schedule_row_is_static_and_honest(self, seeded_app):
        import uuid

        from app.web.router import _source_inventory
        from src.repositories import source_connections_repo

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={"tenant_id": "t1", "client_id": "c1"},
        )
        try:
            inv = _source_inventory()
            schedule = inv["pipelines"][conn_id]["file_source"]["schedule"]
            assert schedule["text"] == "built-in crawler"
            # TCRD-226's in-Agnes schedule state is a SEPARATE, additive
            # sub-object — a fresh connection with no scheduled runs reads
            # honestly off (never a stale/guessed default). `sharepoint.
            # enabled` is off by default -> the honest-UI gate reads
            # "not ready, extraction_disabled" (the same slug the manual
            # trigger's 409 would use for this exact instance state).
            assert schedule["in_agnes"] == {
                "enabled": False,
                "schedule": None,
                "last_run_at": None,
                "next_run_at": None,
                "extraction_ready": False,
                "extraction_unready_reason": "extraction_disabled",
                # The "Extract facts now" gate: the connector switch is
                # checked first (the whole admin surface 409s without it),
                # then the pass's own two switches.
                "facts_extraction_ready": False,
                "facts_extraction_unready_switch": "sharepoint.enabled",
            }
        finally:
            source_connections_repo().delete(conn_id)

    def test_in_agnes_schedule_reflects_live_config_and_dispatch_state(self, seeded_app, monkeypatch):
        """TCRD-226: enabling extraction + configuring a cadence + a
        recorded dispatch on the connection's own config all show up in the
        card's `schedule.in_agnes` sub-object — the same state the sweep
        (`POST .../extraction/run-due`) and the manual trigger
        (`POST .../extract`) read and write."""
        import uuid
        from datetime import datetime

        from app.web.router import _source_inventory
        from src.repositories import source_connections_repo

        monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")

        def _fake_get_value(*keys, default=None):
            if keys == ("extraction", "schedule"):
                return "every 4h"
            return default

        monkeypatch.setattr("app.instance_config.get_value", _fake_get_value)

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        last_run_at = datetime(2026, 8, 29, 8, 0, 0, tzinfo=UTC).isoformat()
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={
                "tenant_id": "t1",
                "client_id": "c1",
                "extraction": {"last_run_at": last_run_at, "last_job_id": "job-1"},
            },
        )
        try:
            inv = _source_inventory()
            in_agnes = inv["pipelines"][conn_id]["file_source"]["schedule"]["in_agnes"]
            assert in_agnes["enabled"] is True
            assert in_agnes["schedule"] == "every 4h"
            assert in_agnes["last_run_at"] == last_run_at
            # next_due_at(every 4h, last_run_at) == last_run_at + 4h.
            assert in_agnes["next_run_at"] == "2026-08-29T12:00:00+00:00"
            # Builtin-only world: no producer to configure. With the
            # `extraction` extra installed (the test venv has it), enabled
            # means ready — the second gate is only the dependency probe.
            assert in_agnes["extraction_ready"] is True
            assert in_agnes["extraction_unready_reason"] is None
        finally:
            source_connections_repo().delete(conn_id)

    def test_in_agnes_schedule_is_ready_when_enabled_and_producer_configured(self, seeded_app, monkeypatch):
        """The honest-UI gate flips to ready only once BOTH gates the
        manual trigger checks (`_extraction_readiness`) pass — mirrors
        `test_in_agnes_schedule_reflects_live_config_and_dispatch_state`
        but with a producer command configured, the state a real "Run
        extraction now" click needs to actually succeed."""
        import uuid

        from app.web.router import _source_inventory
        from src.repositories import source_connections_repo

        monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")

        def _fake_get_value(*keys, default=None):
            if keys == ("extraction", "producer", "command"):
                return "python -m fake_producer"
            return default

        monkeypatch.setattr("app.instance_config.get_value", _fake_get_value)

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={"tenant_id": "t1", "client_id": "c1"},
        )
        try:
            inv = _source_inventory()
            in_agnes = inv["pipelines"][conn_id]["file_source"]["schedule"]["in_agnes"]
            assert in_agnes["extraction_ready"] is True
            assert in_agnes["extraction_unready_reason"] is None
        finally:
            source_connections_repo().delete(conn_id)

    def test_facts_extraction_gate_names_the_first_switch_that_is_off(self, seeded_app, monkeypatch):
        """`facts_extraction_ready` mirrors `_facts_extraction_readiness`
        (the SAME two switches the `sharepoint-facts-extraction` job honors)
        behind the connector switch, and `facts_extraction_unready_switch`
        names the first one that is off — the card renders that key as the
        button's disabled reason, so a click can never 409 on a switch the
        page already knew about."""
        import uuid

        from app.web.router import _source_inventory
        from src.repositories import source_connections_repo

        monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
        configured: dict = {}

        def _fake_get_value(*keys, default=None):
            node = configured
            for key in keys:
                if isinstance(node, dict) and key in node:
                    node = node[key]
                else:
                    return default
            return node

        monkeypatch.setattr("app.instance_config.get_value", _fake_get_value)

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={"tenant_id": "t1", "client_id": "c1"},
        )
        try:

            def _gate():
                return _source_inventory()["pipelines"][conn_id]["file_source"]["schedule"]["in_agnes"]

            g = _gate()
            assert g["facts_extraction_ready"] is False
            assert g["facts_extraction_unready_switch"] == "extraction.facts.enabled"

            configured["extraction"] = {"facts": {"enabled": True}}
            g = _gate()
            assert g["facts_extraction_ready"] is False
            assert g["facts_extraction_unready_switch"] == "graph.enabled"

            configured["facts"] = {"enabled": True}
            g = _gate()
            assert g["facts_extraction_ready"] is True
            assert g["facts_extraction_unready_switch"] is None
        finally:
            source_connections_repo().delete(conn_id)

    def test_certificate_row_reports_a_resolution_error_without_crashing(self, seeded_app):
        """A misconfigured connection (no tenant_id/client_id) must not take
        the whole card down — the certificate row carries the error text
        instead, same "status row, not a gate" posture every other cell on
        this page follows."""
        import uuid

        from app.web.router import _source_inventory
        from src.repositories import source_connections_repo

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={},
        )
        try:
            inv = _source_inventory()
            cert = inv["pipelines"][conn_id]["file_source"]["certificate"]
            assert cert["origin"] is None
            assert cert["error"] is not None
            assert "tenant_id" in cert["error"]
        finally:
            source_connections_repo().delete(conn_id)

    def test_a_vault_certificate_reports_its_set_date_not_an_error(self, seeded_app, monkeypatch):
        """The vault leg had no end-to-end cover here, and that is where it
        broke: the repos hand back ``str(row[0])`` while this cell calls
        ``.isoformat()``, so the AttributeError landed in the block's own
        ``except`` and a working certificate rendered as unconfigured with a
        stray Python error in its place.
        """
        import uuid

        from app.web.router import _source_inventory
        from src.repositories import source_connections_repo

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Vault SharePoint",
            source_type="sharepoint",
            config={"tenant_id": "t1", "client_id": "c1"},
        )

        class _VaultRepo:
            def get(self, connection_id):
                return "-----BEGIN PRIVATE KEY-----\nvalue\n-----END PRIVATE KEY-----"

            def updated_at(self, connection_id):
                return "2026-08-20 12:00:00"

        monkeypatch.setattr("src.repositories.connection_secrets_repo", lambda: _VaultRepo())
        try:
            cert = _source_inventory()["pipelines"][conn_id]["file_source"]["certificate"]
            assert cert["error"] is None, f"a resolvable vault credential must not report an error: {cert}"
            assert cert["origin"] == "vault"
            assert cert["set_at"] and cert["set_at"].startswith("2026-08-20T12:00:00")
            assert "-----BEGIN PRIVATE KEY-----" not in str(cert)
        finally:
            source_connections_repo().delete(conn_id)

    def test_certificate_row_never_carries_the_value(self, seeded_app, monkeypatch):
        import uuid

        from app.web.router import _source_inventory
        from src.repositories import source_connections_repo

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={"tenant_id": "t1", "client_id": "c1", "cert_private_key_env": "SHAREPOINT_CERT_PRIVATE_KEY"},
        )
        monkeypatch.setenv(
            "SHAREPOINT_CERT_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\nvalue\n-----END PRIVATE KEY-----"
        )
        try:
            inv = _source_inventory()
            cert = inv["pipelines"][conn_id]["file_source"]["certificate"]
            assert cert["origin"] == "env"
            assert cert["env_name"] == "SHAREPOINT_CERT_PRIVATE_KEY"
            assert "-----BEGIN PRIVATE KEY-----" not in str(cert)
            # No CERTIFICATE PEM block in this stored value -> a clean typed
            # absence, not a missing key / a crash.
            assert cert["metadata_reason"] == "no_certificate_configured"
            assert "thumbprint_x5t" not in cert
        finally:
            source_connections_repo().delete(conn_id)

    def test_certificate_metadata_flows_through_from_a_real_certificate(self, seeded_app, monkeypatch):
        """The thumbprint/subject/expiry `certificate_metadata` derives are
        merged into the same cell the settings-resolution fields already
        populate — one certificate row, not two competing sources of truth."""
        import datetime
        import uuid

        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.x509.oid import NameOID

        from app.web.router import _source_inventory
        from src.repositories import source_connections_repo

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "agnes-test")])
        cert = (
            x509.CertificateBuilder()
            .subject_name(subject)
            .issuer_name(issuer)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(datetime.datetime.now(datetime.UTC) - datetime.timedelta(days=1))
            .not_valid_after(datetime.datetime.now(datetime.UTC) + datetime.timedelta(days=90))
            .sign(key, hashes.SHA256())
        )
        cert_pem = cert.public_bytes(serialization.Encoding.PEM).decode()
        key_pem = key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.PKCS8,
            encryption_algorithm=serialization.NoEncryption(),
        ).decode()
        pem = cert_pem + key_pem

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={"tenant_id": "t1", "client_id": "c1", "cert_private_key_env": "SHAREPOINT_CERT_PRIVATE_KEY"},
        )
        monkeypatch.setenv("SHAREPOINT_CERT_PRIVATE_KEY", pem)
        try:
            inv = _source_inventory()
            cert_cell = inv["pipelines"][conn_id]["file_source"]["certificate"]
            assert cert_cell["origin"] == "env"  # settings-resolution field, unaffected
            assert cert_cell["subject"] == "CN=agnes-test"
            assert cert_cell["issuer"] == "CN=agnes-test"
            assert cert_cell["status"] == "ok"
            assert cert_cell["thumbprint_x5t"]
            assert "-----BEGIN PRIVATE KEY-----" not in str(cert_cell)
        finally:
            source_connections_repo().delete(conn_id)


class TestSharePointSourceCardRendering:
    """`_sharepointPipelineStripHtml` / `_sharepointFactsHtml` /
    `toggleFileSourceDrawer` executed for real via `node` against a seeded
    `SOURCE_PIPELINES` fixture — proves the RENDERED markup (counts, badge
    counts, drawer content), not just the server-side data shape
    `TestSharePointSourceCard` above pins. Same pattern as
    `TestImportKeboolaConnectionBehavior`.
    """

    _FILE_SOURCE = {
        "crawl": {"documents": 12},
        "extract": {"indexed": 9, "processing": 2, "needs_review": 1},
        # Never server-rendered (perf follow-up, 2026-09-03) — the strip
        # shows a loading placeholder and fills it in from
        # `GET .../facts-graph-counts` client-side; `None` is the REAL shape
        # `_source_pipelines()` now always sends.
        "graph": None,
        "queue": {"items": 3},
        "schedule": {"text": "built-in crawler"},
        "certificate": {"origin": "vault", "env_name": None, "set_at": "2026-08-20T12:00:00+00:00", "error": None},
        "identity": {"groups_matched": 2, "collections_no_group": 1, "collections_total": 3},
        "last_run": {
            "id": "ir_abc123",
            "created_at": "2026-08-27T10:00:00+00:00",
            "rejected_quotes": [{"row": 0, "reason": "verbatim_gate_failed", "doc_id": "doc-a"}],
            "deferred": [{"row": 1, "doc_id": "doc-b"}],
            "protocol_errors": [
                {"row": 2, "reason": "unresolved_doc_id", "doc_id": "doc-c"},
                {"row": 3, "reason": "malformed_edge"},
            ],
            # O7 follow-up: a dropped documents[].source_url — the claim
            # itself still wrote, only its citation link is missing.
            "source_urls_rejected": [{"doc_id": "doc-d", "reason": "not_https"}],
        },
    }

    @staticmethod
    def _extract_function(tpl: str, signature: str) -> str:
        start = tpl.index(signature)
        depth = 0
        started = False
        for i in range(start, len(tpl)):
            ch = tpl[i]
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    return tpl[start : i + 1]
        raise AssertionError(f"unbalanced braces extracting {signature!r}")

    def _run(self, body: str, *, file_source=None) -> dict:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fns = "\n".join(
            self._extract_function(tpl, sig)
            for sig in (
                "function _esc(s) {",
                "function _relAge(minutes) {",
                "function _spLastRunTile(lastCrawl) {",
                "function _spHeadHtml(row) {",
                "function _spExtractionReady(row) {",
                "function _spExtractionUnreadyReasonText(row) {",
                "function _spRunNowPopoverHtml(row) {",
                "function _spStateChip(fs, status) {",
                "function _spPanelHtml(title, toolbarHtml, bodyHtml) {",
                "function _spScopesPanelHtml(row) {",
                "const _spScopesView = {",
                "function _spScopesViewState(connId) {",
                "function _spScopeGroupKey(s) {",
                "function _spScopeLeafName(s) {",
                "function _spScopeUniformColumns(scopes) {",
                "function _spScopesTableHtml(connId, scopes) {",
                "function _spScopesListHtml(connId, scopes, uniform) {",
                "function _spScopesTableShellHtml(connId, scopes, uniform, opts) {",
                "function _spAccessBadge(s) {",
                "function _spAnonymizeBadge(s) {",
                "function _spScopeTableRowHtml(connId, s, uniform, opts) {",
                "function _spScopeMinModifiedBadge(s) {",
                "function _spRunsPanelHtml(row) {",
                "function _spNotIndexedPanelHtml(row) {",
                "function _spFactsPanelHtml(row) {",
                "function _spAccessPanelHtml(row) {",
                "function _spMapGroupRowHtml(name, selectedIds, groups) {",
                "function _spSettingsPanelHtml(row) {",
                "function _sharepointFactsHtml(row) {",
                "function _extRenderFactsPolicy(row) {",
                "function _extRenderCrawlFilter(row) {",
                "function _extConfigRowHtml(connId) {",
                "const SP_REJECTION_REASON_TEXT = {",
                "function _spRejectionReasonText(reason) {",
                "const EXTRACTION_UNREADY_REASON_TEXT = {",
                "function _extractionUnreadyReasonText(reason) {",
                "const FACTS_EXTRACTION_UNREADY_TEXT = {",
                "function _factsExtractionUnreadyText(switchKey) {",
                "function _spGroupRejectionRows(rows) {",
                "function _spRejectionRowHtml(r) {",
                "function toggleFileSourceDrawer(connId, category) {",
            )
        )
        fs = file_source if file_source is not None else self._FILE_SOURCE
        script = f"""
{fns}

const SOURCE_PIPELINES = {{ "sp-conn-1": {{ file_source: {json.dumps(fs)} }} }};
const _elements = {{ "ds-fs-drawer-sp-conn-1": {{ dataset: {{}}, hidden: true, innerHTML: "" }} }};
const document = {{ getElementById: (id) => _elements[id] }};
const row = {{ id: "sp-conn-1", source_type: "sharepoint" }};

{body}
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    # -- Run now ▾ popover + head trigger (TCRD-226, source-card redesign §2.3) --

    def test_run_extraction_now_button_always_renders_but_defaults_disabled(self):
        """The `Run now ▾` button never disappears — even on an older/
        degraded cell shape (the fixture above carries no `schedule.
        in_agnes` at all) `_spExtractionReady` still answers, fail closed
        ("not ready" when the field is missing). See
        `test_in_agnes_schedule_ready_enables_the_run_button` for the
        enabled case."""
        result = self._run("console.log(JSON.stringify({ ready: _spExtractionReady(row) }));")
        assert result["ready"] is False

    def test_in_agnes_schedule_ready_enables_the_run_button(self):
        fs = dict(self._FILE_SOURCE)
        fs["schedule"] = {
            **fs["schedule"],
            "in_agnes": {
                "enabled": True,
                "schedule": "every 4h",
                "last_run_at": "2026-08-29T08:00:00+00:00",
                "next_run_at": "2026-08-29T12:00:00+00:00",
                "extraction_ready": True,
                "extraction_unready_reason": None,
                "facts_extraction_ready": True,
                "facts_extraction_unready_switch": None,
            },
        }
        result = self._run(
            "console.log(JSON.stringify({ ready: _spExtractionReady(row), reason: _spExtractionUnreadyReasonText(row) }));",
            file_source=fs,
        )
        assert result["ready"] is True
        assert result["reason"] == ""

    def test_in_agnes_schedule_disabled_shows_the_reason_and_disables_the_button(self):
        fs = dict(self._FILE_SOURCE)
        fs["schedule"] = {
            **fs["schedule"],
            "in_agnes": {
                "enabled": False,
                "schedule": None,
                "last_run_at": None,
                "next_run_at": None,
                "extraction_ready": False,
                "extraction_unready_reason": "extraction_disabled",
            },
        }
        result = self._run(
            "console.log(JSON.stringify({ ready: _spExtractionReady(row), reason: _spExtractionUnreadyReasonText(row) }));",
            file_source=fs,
        )
        assert result["ready"] is False
        assert "connector is disabled on this instance" in result["reason"]

    def test_in_agnes_schedule_missing_deps_shows_the_reason_and_disables_the_button(self):
        """A DIFFERENT unready reason than the disabled case above — the
        instance has `extraction.enabled: true` but the `extraction` extra
        is not installed, the exact state a click would otherwise 409
        `extraction_dependencies_missing` for."""
        fs = dict(self._FILE_SOURCE)
        fs["schedule"] = {
            **fs["schedule"],
            "in_agnes": {
                "enabled": True,
                "schedule": None,
                "last_run_at": None,
                "next_run_at": None,
                "extraction_ready": False,
                "extraction_unready_reason": "extraction_dependencies_missing",
            },
        }
        result = self._run(
            "console.log(JSON.stringify({ ready: _spExtractionReady(row), reason: _spExtractionUnreadyReasonText(row) }));",
            file_source=fs,
        )
        assert result["ready"] is False
        assert "extraction dependencies are not installed" in result["reason"].lower()

    # -- humanized rejection rows (TCRD-240/241 live-use follow-up) --------

    # -- sharing-state row (rephrased from "Identity matching") ------------

    def test_sharing_row_ok_when_every_scope_collection_has_a_group(self):
        """The old standalone "Sharing" row retired — its verdict now lives
        in the head's `Shared with` tile (`_spHeadHtml`, source-card
        redesign §2.1) and, per-scope, the Access panel."""
        fs = dict(self._FILE_SOURCE)
        fs["identity"] = {
            "groups_matched": 2,
            "collections_no_group": 0,
            "collections_total": 2,
            "group_names": ["Finance", "Legal"],
        }
        result = self._run("console.log(JSON.stringify({ html: _spHeadHtml(row) }));", file_source=fs)
        html = result["html"]
        assert "Finance, Legal" in html

    # -- scope rows (spec follow-up: clickable into the wizard) ------------

    def _run_scope_row(self, scope: dict) -> str:
        """`_spScopeTableRowHtml` executed directly — the per-scope TABLE
        ROW renderer used by `_spLoadScopesAndAccess`'s fetch-on-expand
        table (perf follow-up, 2026-09-03: the fetch itself is out of reach
        for this synchronous node harness, but the pure rendering function
        it calls is not). Replaces `_spScopeRowHtml`/the old `<li>` list —
        the Scopes panel is a `<table class="sp-scopes">` now (§2.2)."""
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = read_admin_data_sources_source()
        fns = "\n".join(
            self._extract_function(tpl, sig)
            for sig in (
                "function _esc(s) {",
                "function _spScopeMinModifiedBadge(s) {",
                "function _spAccessBadge(s) {",
                "function _spAnonymizeBadge(s) {",
                "function _spScopeLeafName(s) {",
                "function _spScopeTableRowHtml(connId, s, uniform, opts) {",
            )
        )
        # No hoisted columns and the full path: this harness renders ONE row
        # in isolation, which is what `_spScopeUniformColumns` declines to
        # collapse anyway (a single scope shares nothing with anything).
        script = f"""
{fns}
console.log(JSON.stringify({{ html: _spScopeTableRowHtml("sp-conn-1", {json.dumps(scope)}, {{}}, {{}}) }}));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)["html"]

    # ── The scopes list at scale ──────────────────────────────────────────
    # A live connection carries 388 confirmed scopes, and the table rendered
    # one six-column row for each — 2 716 controls, five of the six columns
    # holding the SAME value on every row. These pin the collapse.

    @staticmethod
    def _scopes(n, *, prefix="Clients/Region One", **over):
        base = {
            "collection": {"id": "c", "slug": "s", "name": "Coll"},
            "no_group_warning": False,
            "access_mode": "manual",
            "min_modified": {"value": "2023-12-31", "source": "connection", "own_value": None},
            "anonymize": False,
        }
        return [
            {**base, "source_scope_id": f"s{i}", "display_path": f"{prefix}/Customer {i}", **over} for i in range(n)
        ]

    def _scopes_table(self, scopes, body_extra=""):
        import json

        return self._run(
            f"const scopes = {json.dumps(scopes)};\n{body_extra}"
            'console.log(JSON.stringify({ html: _spScopesTableHtml("sp-conn-1", scopes) }));'
        )["html"]

    def test_columns_identical_on_every_scope_are_stated_once_and_dropped(self):
        """The readability fix: 8 folders that share Since / Access /
        Anonymize repeat one fact 24 times. Report each once above the
        table and drop its column, leaving what actually differs.

        Deliberately a SHORT list, so this asserts the column collapse on
        its own rather than through a collapsed group with no table in it
        at all."""
        html = self._scopes_table(self._scopes(8))
        assert "Same on all 8 folders" in html
        assert "since 2023-12-31 (default)" in html
        assert "You manage" in html
        # A shared value of "nothing set" is still a fact, and saying it in
        # words is what keeps a dropped column from looking like a missing
        # feature.
        assert "none" in html
        # The collapsed columns are gone from the header; Folder and
        # Collection — the ones that differ per row — stay.
        assert "<th>Since</th>" not in html
        assert "<th>Access</th>" not in html
        assert "<th>Anonymize</th>" not in html
        assert "<th>Folder</th>" in html
        assert "<th>Collection</th>" in html

    # -- SharePoint permissions snapshot (TCRD-296 gap #79) -----------------

    def _run_acl_snapshot_scope_row(self, scope: dict) -> str:
        """`_spAclSnapshotScopeRowHtml` executed directly — the per-scope
        principal-list renderer used by `toggleSpAclSnapshotDrawer`'s
        fetch-on-expand drawer (its own async `fetch()` is out of reach for
        this synchronous node harness, but the pure rendering function it
        calls is not — same split as `_run_scope_row` above)."""
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fns = "\n".join(
            self._extract_function(tpl, sig)
            for sig in ("function _esc(s) {", "function _spAclSnapshotScopeRowHtml(scope) {")
        )
        script = f"""
{fns}
console.log(JSON.stringify({{ html: _spAclSnapshotScopeRowHtml({json.dumps(scope)}) }}));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)["html"]

    def test_acl_snapshot_scope_row_escapes_principal_names(self):
        """Untrusted names (a SharePoint display name is admin/producer
        content, not Agnes-controlled) must never reach innerHTML raw."""
        html = self._run_acl_snapshot_scope_row(
            {
                "source_scope_id": "s2",
                "display_path": "<img src=x onerror=alert(1)>",
                "principals": [{"principal_kind": "user", "display_name": "<script>alert(1)</script>"}],
            }
        )
        assert "<script>" not in html
        assert "<img" not in html

    # -- anonymization row (spec §9.2/§13.2): requested vs declared --------

    def test_anonymize_badge_warns_when_requested_but_not_declared(self):
        out = self._run(
            "console.log(JSON.stringify({ html: _spAnonymizeBadge({ anonymize: true, anonymization_declared: false }) }));"
        )
        html = out["html"]
        assert "Requested" in html
        # Never claims "anonymized" for a scope nothing has declared yet.
        assert "Anonymized" not in html
        assert "badge-warn" in html


class TestSourceTypeAwareActionsMenu:
    """`_sourceMenuItems(row)` — a SharePoint connection gets its OWN verb
    set (spec follow-up, TCRD-240/241 live-use feedback: the Keboola-only
    items "meaningless/dangerous" on a file source, and no direct scope-
    management entry at all). Executed for real via `node`, not just
    string-matched, so a future edit that keeps the SharePoint branch's
    literal strings but breaks the guard (e.g. falls through to the
    Keboola branch) would fail this."""

    _extract_function = staticmethod(TestSharePointSourceCardRendering._extract_function)

    def _run(self, row: dict) -> str:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fns = "\n".join(
            self._extract_function(tpl, sig) for sig in ("function _esc(s) {", "function _sourceMenuItems(row) {")
        )
        script = f"""
{fns}

console.log(_sourceMenuItems({json.dumps(row)}));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc.stdout

    # Source-card redesign §2.1/§4: the SharePoint overflow menu shrinks to
    # four items — everything else now has a home in one of the six panels
    # (Scopes' `+ Add folders…`, the head's `Run now ▾`, Facts/Access
    # panels, Settings › Legacy tools / Credential).
    _SP_ONLY_ITEMS = [
        "Rename…",
        "Test connection",
        "Open fleet view",
        "Delete source",
    ]
    _KEBOOLA_ONLY_ITEMS = [
        "Add tables…",
        "Rotate storage token",
        "Semantic-layer token",
        "chat tools",
        "Make default project",
    ]

    def test_keboola_only_items_are_pruned_for_other_source_types(self):
        """TCRD-347 item 3: Rotate storage token / Semantic-layer token /
        Make default project / chat tools are Keboola concepts (a Storage
        API token, a Metastore master token, a multi-project default, and
        chat tools derived from a Keboola MCP token per
        `_chatToolsFactHtml`) — a Snowflake row must not offer any of them,
        the same way the SharePoint branch above prunes its own menu.

        Chat tools was the one item the first cut missed (Devin review on
        #2732): its button sat right after the `isKeboola ? ... : ""`
        ternary instead of inside it, so every non-Keboola row still showed
        "Turn on chat tools" and could POST
        /api/admin/source-connections/<id>/chat-tools for a connection with
        no Keboola token to derive tools from."""
        html = self._run(
            {
                "id": "sf-conn-1",
                "source_type": "snowflake",
                "name": "Corp Snowflake",
                "is_default": False,
                "has_master_secret": False,
                "has_chat_tools": False,
            }
        )
        for item in (
            "Rotate storage token",
            "Set token",
            "Semantic-layer token",
            "Make default project",
            "Turn on chat tools",
            "Turn off chat tools",
        ):
            assert item not in html, f"Keboola-only item {item!r} leaked into the Snowflake menu"
        assert "toggleChatTools('sf-conn-1'" not in html
        assert "Add tables…" in html
        assert "testConn('sf-conn-1')" in html
        assert "deleteConn('sf-conn-1')" in html


class TestManageScopesButtonOnTheCard:
    """The collapsed card's primary "Manage scopes" button — the owner's
    explicit demand ("a dumb path, make it clickable") for a direct, one-
    click entry into the wizard bound to THIS connection, sitting next to
    the Actions dropdown rather than buried inside it."""

    _extract_function = staticmethod(TestSharePointSourceCardRendering._extract_function)

    def _run(self, row: dict) -> str:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fn = self._extract_function(tpl, "function _connectionCardHtml(row) {")
        script = f"""
function _esc(s) {{ return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;"); }}
function _connector(t) {{ return {{ abbr: "?", cls: "local" }}; }}
function _connectorLogo(t) {{ return ""; }}
function _sourceHealth(row) {{ return null; }}
function _sourceSubtitle(row) {{ return ""; }}
function _pipelineStripHtml(row) {{ return ""; }}
function _nextStepHtml(row) {{ return ""; }}
function _sharepointFactsHtml(row) {{ return ""; }}
function _secretBadgeHtml(row) {{ return ""; }}
function _masterTokenFactHtml(row) {{ return ""; }}
function _chatToolsFactHtml(row) {{ return ""; }}
function _spExtractionReady(row) {{ return true; }}
function _spExtractionUnreadyReasonText(row) {{ return ""; }}
const ICO_CHEVRON = "";
const ICO_CARET = "";

{fn}

console.log(_connectionCardHtml({json.dumps(row)}));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc.stdout

    def test_present_and_wired_on_a_sharepoint_card(self):
        """The primary action button changed from "Manage scopes" to
        "Run now ▾" (source-card redesign §2.1) — `+ Add folders…`, in the
        Scopes panel, is the new direct entry into the wizard."""
        html = self._run({"id": "sp-conn-1", "source_type": "sharepoint", "name": "Corp SharePoint"})
        assert "Run now" in html
        assert "toggleSpRunNowPopover('sp-conn-1')" in html
        assert 'id="sp-stop-btn-sp-conn-1"' in html
        assert 'id="sp-cancel-btn-sp-conn-1"' in html

    def test_absent_on_a_keboola_card(self):
        html = self._run({"id": "kbc-conn-1", "source_type": "keboola", "name": "Corp Keboola"})
        assert "Run now" not in html
        assert 'id="sp-runnow-btn-kbc-conn-1"' not in html


class TestGenericRenameOnTheCard:
    """TCRD-347 item 2: a half-finished Keboola connection named e.g.
    "Untitled project 1700000000" used to be reachable only through
    Delete — the inline rename row + Save/Cancel pair SharePoint's own
    Settings panel already had, generalized onto the generic (non-
    SharePoint, non-derived) card's own Name fact rather than duplicated."""

    _extract_function = staticmethod(TestSharePointSourceCardRendering._extract_function)
    _run = TestManageScopesButtonOnTheCard._run

    def test_a_non_sharepoint_card_has_a_name_fact_with_rename(self):
        html = self._run({"id": "kbc-conn-3", "source_type": "keboola", "name": "Untitled project 1700000000"})
        assert "Untitled project 1700000000" in html
        assert "toggleRenameRow('kbc-conn-3')" in html
        assert 'id="rename-row-kbc-conn-3"' in html
        assert 'id="rename-input-kbc-conn-3"' in html
        assert "saveRename('kbc-conn-3')" in html

    def test_the_sharepoint_card_uses_the_same_generic_functions(self):
        """Not a parallel implementation: SharePoint's own rename row was
        renamed onto the same toggleRenameRow/saveRename pair, not kept as
        a second, SharePoint-only copy."""
        from tests._admin_data_sources_source import read_admin_data_sources_source

        source = read_admin_data_sources_source()
        assert "toggleSpRenameRow" not in source
        assert "openSpSettingsRename" not in source
        assert "saveSpRename" not in source
        assert "sp-rename-row-" not in source
        assert "sp-rename-input-" not in source


class TestSharePointWizardShareBadgeRendering:
    """`spRenderShare` (the connect wizard's step-3 share preview, spec
    §13.2) executed for real via `node` — the badge this task exists to
    fix: `anonymize=true` alone must never render "anonymized"; that word
    is earned only once the scope row's server-computed
    `anonymization_declared` is also true. Same node-harness pattern as
    `TestSharePointSourceCardRendering`."""

    _extract_function = staticmethod(TestSharePointSourceCardRendering._extract_function)

    def _run(self, items: list) -> str:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fns = "\n".join(
            self._extract_function(tpl, sig) for sig in ("function spEsc(s) {", "function spRenderShare(items) {")
        )
        script = f"""
{fns}

const _host = {{ innerHTML: "", querySelectorAll: () => [] }};
const document = {{ getElementById: (id) => (id === "spw-share-rows" ? _host : null) }};
let spPendingGroups = {{}};
let spPendingMinModified = {{}};
let spGroups = [];
// `spRenderShare` reads `spUniquePerms[source_scope_id]` for its advisory
// summary line — an empty map here means "nothing flagged", which is
// exactly right for this class: it is not exercising that summary, only
// the anonymize badge ladder.
let spUniquePerms = {{}};
const items = {json.dumps(items)};

spRenderShare(items);
console.log(_host.innerHTML);
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc.stdout

    def _row(self, **overrides) -> dict:
        row = {
            "source_scope_id": "scope-1",
            "display_path": "Contracts",
            "anonymize": False,
            "anonymization_declared": False,
            "collection_id": "col_a",
            "collection": {"id": "col_a", "slug": "contracts", "name": "Contracts"},
            "group_ids": ["g1"],
        }
        row.update(overrides)
        return row

    def test_requested_but_not_declared_shows_requested_warn_badge(self):
        html = self._run([self._row(anonymize=True, anonymization_declared=False)])
        assert "anonymization requested" in html
        assert ">anonymized<" not in html
        assert 'sp-badge--anon"' in html
        assert "sp-badge--anon-declared" not in html

    def test_declared_shows_anonymized_ok_badge(self):
        html = self._run([self._row(anonymize=True, anonymization_declared=True)])
        assert ">anonymized<" in html
        assert "anonymization requested" not in html
        assert "sp-badge--anon-declared" in html

    def test_declared_true_but_anonymize_false_shows_no_badge(self):
        """A defensive edge case: the server never produces this
        combination (declared implies anonymize was true when the run
        landed), but the client must not invent a claim from a stale
        `anonymization_declared` alone."""
        html = self._run([self._row(anonymize=False, anonymization_declared=True)])
        assert "sp-badge--anon" not in html


class TestSourceCardSubtitleIdentity:
    """`_sourceSubtitle` executed for real via `node`. A SharePoint connection
    has no `config.stack_url` — the generic branch always fell through to
    the literal `"(no connection URL)"`, which is not an honest fact about a
    SharePoint connection (there is no connection URL to report). Pins the
    SharePoint-specific identity line (tenant + scope summary) and that
    every non-SharePoint card is byte-for-byte unchanged.
    """

    @staticmethod
    def _extract_function(tpl: str, signature: str) -> str:
        start = tpl.index(signature)
        depth = 0
        started = False
        for i in range(start, len(tpl)):
            ch = tpl[i]
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    return tpl[start : i + 1]
        raise AssertionError(f"unbalanced braces extracting {signature!r}")

    def _run(self, row: dict) -> str:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fns = "\n".join(
            self._extract_function(tpl, sig)
            for sig in (
                "function _esc(s) {",
                "function _sourceSubtitle(row) {",
                "function _sharepointIdentityLine(config) {",
            )
        )
        script = f"""
{fns}

const row = {json.dumps(row)};
console.log(_sourceSubtitle(row));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return proc.stdout.strip()

    def test_sharepoint_card_shows_tenant_and_single_shared_site(self):
        row = {
            "derived": False,
            "source_type": "sharepoint",
            "config": {
                "tenant_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
                "scopes": [
                    {
                        "source_scope_id": "s1",
                        "display_path": "Communication site / Shared Documents",
                        "anonymize": False,
                        "collection_id": "c1",
                    },
                    {
                        "source_scope_id": "s2",
                        "display_path": "Communication site / Reports",
                        "anonymize": False,
                        "collection_id": "c2",
                    },
                ],
            },
        }
        out = self._run(row)
        assert "(no connection URL)" not in out
        assert "<code>a1b2c3d4…</code>" in out
        assert "2 scopes · Communication site" in out

    def test_sharepoint_identity_line_escapes_the_site_name(self):
        """`display_path` comes from a SharePoint site name — untrusted text
        rendered into innerHTML — so the site label must go through `_esc`
        like everything else on the card."""
        row = {
            "derived": False,
            "source_type": "sharepoint",
            "config": {
                "tenant_id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
                "scopes": [
                    {
                        "source_scope_id": "s1",
                        "display_path": "<img src=x onerror=alert(1)> / Docs",
                        "anonymize": False,
                        "collection_id": "c1",
                    },
                ],
            },
        }
        out = self._run(row)
        assert "<img" not in out
        assert "&lt;img" in out


def test_register_error_text_is_not_html_escaped_before_textcontent(seeded_app):
    """`_registerErrorText` output goes to `textContent`, so it must not be
    `_esc`'d first.

    `textContent` escapes by assignment; running the string through `_esc`
    beforehand double-escapes it, so the upstream reason this surface exists to
    relay — `Catalog Error: Table with name X does not exist! Did you mean "Y"?`
    — reaches the operator as `Did you mean &quot;Y&quot;?`. Not an XSS risk
    (every one of the three sinks is `textContent`, never `innerHTML`), just a
    mangled message on the one line that matters. The single-row path already
    omits `_esc`; the two bulk-register paths did not.
    """
    from tests._admin_data_sources_source import fetch_admin_data_sources_page

    html = fetch_admin_data_sources_page(seeded_app)
    assert "_esc(_registerErrorText(" not in html, (
        "a register-error string is HTML-escaped before being assigned to "
        "textContent — the operator sees &quot; entities instead of the quoted "
        "identifier the server suggested"
    )
    assert "_registerErrorText(" in html, "guard has nothing to check — helper is gone"


class TestSourcePipelinesEndpoint:
    """`GET /api/admin/source-pipelines` — the pipeline strip as data.

    The page inlines the same dict at render time (`SOURCE_PIPELINES`), so
    every card froze at whatever was true when the HTML was built: an admin
    who registered tables through the wizard kept reading "Add the first
    tables →" until they hard-reloaded. This endpoint is what the page
    re-reads after each mutation — read-only, admin-gated exactly like the
    page it serves.
    """

    def _get(self, seeded_app, token):
        return seeded_app["client"].get(
            "/api/admin/source-pipelines",
            headers={"Authorization": f"Bearer {token}"},
        )

    def test_admin_gets_the_strip_dict(self, seeded_app):
        import uuid

        from src.repositories import source_connections_repo

        conn_id = f"pipeapi-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"Pipe API {conn_id[-4:]}",
            source_type="keboola",
            config={"stack_url": "https://connection.example.com"},
        )
        try:
            resp = self._get(seeded_app, seeded_app["admin_token"])
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert conn_id in body
            assert set(body[conn_id]) == {"tables", "sync", "semantic", "feeds"}
            assert body[conn_id]["tables"]["count"] == 0
        finally:
            source_connections_repo().delete(conn_id)

    def test_it_serves_the_same_dict_the_template_inlines(self, seeded_app):
        """No new data — it is `_source_pipelines()`, the page's own context."""
        from app.web.router import _source_pipelines

        resp = self._get(seeded_app, seeded_app["admin_token"])
        assert resp.status_code == 200
        assert set(resp.json()) == set(_source_pipelines())

    def test_a_registration_after_page_render_is_visible_without_a_reload(self, seeded_app):
        """The A14 regression, end to end: register a table AFTER the page
        HTML was built, and the endpoint must already know about it."""
        import uuid

        from src.repositories import source_connections_repo, table_registry_repo

        conn_id = f"pipefresh-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"Pipe Fresh {conn_id[-4:]}",
            source_type="keboola",
            config={"stack_url": "https://connection.example.com"},
        )
        c = seeded_app["client"]
        auth = {"Authorization": f"Bearer {seeded_app['admin_token']}"}
        page = c.get("/_legacy/admin/data-sources", headers=auth).text
        assert f'"{conn_id}"' in page  # the stale snapshot the page froze

        tid = f"pipefresh-{uuid.uuid4().hex[:6]}"
        table_registry_repo().register(
            id=tid,
            name=f"pipe_fresh_{tid[-6:]}",
            source_type="keboola",
            bucket="in.c-test",
            source_table="pipe_fresh",
            query_mode="local",
            connection_id=conn_id,
        )
        try:
            body = self._get(seeded_app, seeded_app["admin_token"]).json()
            assert body[conn_id]["tables"]["count"] == 1
        finally:
            table_registry_repo().unregister(tid)
            source_connections_repo().delete(conn_id)

    def test_non_admin_is_refused(self, seeded_app):
        assert self._get(seeded_app, seeded_app["analyst_token"]).status_code == 403

    def test_unauthenticated_is_refused(self, seeded_app):
        resp = seeded_app["client"].get("/api/admin/source-pipelines")
        assert resp.status_code in (401, 403)


class TestDataSourcesOverviewEndpoint:
    def _get(self, seeded_app, token):
        return seeded_app["client"].get(
            "/api/admin/data-sources/overview",
            headers={"Authorization": f"Bearer {token}"},
        )

    def test_a_connection_row_carries_its_pipeline_cells(self, seeded_app):
        import uuid

        from src.repositories import source_connections_repo

        conn_id = f"overview-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"Overview {conn_id[-4:]}",
            source_type="keboola",
            config={"stack_url": "https://connection.example.com"},
        )
        try:
            resp = self._get(seeded_app, seeded_app["admin_token"])
            assert resp.status_code == 200, resp.text
            body = resp.json()
            assert isinstance(body["can_store_secrets"], bool)
            card = next(s for s in body["sources"] if s["id"] == conn_id)
            assert card["name"] == f"Overview {conn_id[-4:]}"
            assert card["source_type"] == "keboola"
            assert card["derived"] is False
            assert card["tables"]["count"] == 0
            assert card["semantic"] == {"token": False, "metrics": 0, "terms": 0}
            assert card["feeds"]["packages"] == 0
            assert card["cost"] is None
        finally:
            source_connections_repo().delete(conn_id)

    def test_derived_rows_come_after_connection_rows(self, seeded_app, monkeypatch):
        import app.web.router as web_router

        monkeypatch.setattr(
            web_router,
            "_source_inventory",
            lambda user=None: {
                "pipelines": {"derived:jira": {"sync": {"errors": 1, "last_sync": None, "age_minutes": None}}},
                "connections": [{"id": "c1", "source_type": "keboola", "name": "Sales", "is_default": True}],
                "derived": [
                    {
                        "id": "derived:jira",
                        "source_type": "jira",
                        "derived": True,
                        "name": "Jira",
                        "subtitle": "Webhook-driven · incremental",
                        "settings_href": "/admin/sync",
                        "settings_label": "Sync status",
                    }
                ],
            },
        )
        body = self._get(seeded_app, seeded_app["admin_token"]).json()
        assert [s["id"] for s in body["sources"]] == ["c1", "derived:jira"]
        assert body["sources"][-1]["derived"] is True
        assert body["sources"][-1]["sync"]["errors"] == 1
        assert body["sources"][-1]["settings_href"] == "/admin/sync"

    def test_a_sharepoint_cell_is_reduced_to_its_status_inputs(self):
        from app.api.admin import _file_source_cell

        cell = _file_source_cell(
            {
                "certificate": {"status": "expired", "thumbprint": "ab"},
                "last_crawl": {"status": "stalled", "files_done": 3},
                "identity": {"collections_no_group": 2, "group_names": []},
                "schedule": {
                    "text": "built-in crawler",
                    "in_agnes": {
                        "extraction_ready": False,
                        "extraction_unready_reason": "extraction_disabled",
                        "facts_extraction_ready": False,
                        "facts_extraction_unready_switch": "graph.enabled",
                        "next_run_at": "2026-10-22T03:00:00+00:00",
                        "schedule": "0 3 * * *",
                    },
                },
            }
        )
        assert cell.model_dump() == {
            "certificate_status": "expired",
            "crawl_status": "stalled",
            "collections_no_group": 2,
            "collections_total": 0,
            "groups_matched": 0,
            "group_names": [],
            "document_permissions": False,
            "extraction_ready": False,
            "extraction_unready_reason": "extraction_disabled",
            "facts_extraction_ready": False,
            "facts_extraction_unready_switch": "graph.enabled",
            "next_run_at": "2026-10-22T03:00:00+00:00",
            "certificate": {
                "origin": None,
                "env_name": None,
                "set_at": None,
                "auth_method": None,
                "error": None,
                "thumbprint_x5t": None,
                "thumbprint_sha1_hex": None,
                "subject": None,
                "not_after": None,
                "expires_in_days": None,
                "status": "expired",
                "metadata_reason": None,
            },
            "last_run": None,
        }

    def test_non_admin_is_refused(self, seeded_app):
        assert self._get(seeded_app, seeded_app["analyst_token"]).status_code == 403


class TestSourceCardRefreshWiring:
    """Every mutating action on /admin/data-sources re-reads the strip.

    `SOURCE_PIPELINES` is baked into the page at render time, so a card kept
    reporting "Add the first tables → / Never synced / 0 packages" after the
    wizard had registered two dozen tables (A14). The fix is one function —
    `refreshSourcePipelines()` — called from every handler that changes what
    a strip says; a full page reload is the fallback, never the mechanism,
    because it throws away expanded cards and scroll position.
    """

    # Handler → what it changes about a strip.
    HANDLERS = {
        "registerSelected": "registers tables (inline browse + Keboola wizard step 2)",
        "_registerBqRows": "registers BigQuery rows from wizard step 2",
        "_registerSfRows": "registers Snowflake rows from wizard step 2",
        "closeWizard": "the wizard registered/bundled/shared, and is now closing",
        "_createPackagesAndContinue": "creates data packages / attaches tables",
        "_shareAndFinish": "grants packages to groups (the feeds cell)",
        "saveRotatedToken": "stores a storage token",
        "saveMasterToken": "stores the semantic-layer master token",
        "removeMasterToken": "clears the semantic-layer master token",
        "saveSpCertificate": "stores a SharePoint certificate",
        "toggleChatTools": "enables/disables the connection's chat tools",
        "grantChatTools": "grants the derived MCP tools to a group",
        "unbindProject": "clears the connection's project binding",
        "deleteConn": "removes a source (and re-attributes unlinked tables)",
        "setDefaultConn": "moves the default flag between connections",
        "runSpExtraction": "queues a SharePoint extraction run",
        "importKeboolaConnection": "turns the derived card into a real connection",
        "closeSpWizard": "the SharePoint wizard connected/scoped/shared",
    }

    @staticmethod
    def _js_function_body(page: str, name: str) -> str:
        """The source of one top-level JS function, up to the next one."""
        import re

        start = re.search(rf"^(?:async )?function {re.escape(name)}\(", page, re.MULTILINE)
        assert start, f"{name}() is gone from the template — update this guard"
        rest = page[start.end() :]
        nxt = re.search(r"^(?:async )?function ", rest, re.MULTILINE)
        return rest[: nxt.start()] if nxt else rest

    def _page(self, seeded_app) -> str:
        # Perf follow-up (2026-09-03): most of this page's JS moved into
        # extracted static files, so a real HTTP GET's `.text` alone no
        # longer carries it — see tests/_admin_data_sources_source.py.
        from tests._admin_data_sources_source import fetch_admin_data_sources_page

        return fetch_admin_data_sources_page(seeded_app)

    def test_the_refresh_function_reads_the_endpoint(self, seeded_app):
        body = self._js_function_body(self._page(seeded_app), "refreshSourcePipelines")
        assert "/api/admin/source-pipelines" in body

    def test_the_refresh_repaints_instead_of_reloading(self, seeded_app):
        """A reload loses expanded cards and scroll position — the strip is
        repainted in place from the fresh dict instead."""
        page = self._page(seeded_app)
        body = self._js_function_body(page, "refreshSourcePipelines")
        assert "window.location.reload" not in body
        assert "_repaintSourceCards" in body
        repaint = self._js_function_body(page, "_repaintSourceCards")
        assert "_pipelineStripHtml" in repaint
        assert "_sourceHealth" in repaint

    def test_every_mutation_handler_calls_the_refresh(self, seeded_app):
        page = self._page(seeded_app)
        missing = [
            f"{name} ({why})"
            for name, why in self.HANDLERS.items()
            if "refreshSourcePipelines(" not in self._js_function_body(page, name)
        ]
        assert not missing, (
            "these handlers mutate what a source card reports but never re-read "
            "the strip, so the card keeps showing the pre-mutation state until a "
            "hard reload:\n" + "\n".join(f"  {m}" for m in missing)
        )

    def test_the_refresh_is_one_function_not_copy_paste(self, seeded_app):
        """One reader, many callers — nobody re-implements the fetch."""
        page = self._page(seeded_app)
        assert page.count('fetch("/api/admin/source-pipelines"') == 1

    # The strip is not the whole card. These handlers also change something
    # the card BODY or head draws from the connection ROW (`config`, secret
    # presence, chat-tools state, or the row's very existence), and the strip
    # endpoint does not carry rows — so they re-read the list too.
    REDRAWERS = {
        "importKeboolaConnection": "the derived card becomes a real connection row",
        "saveSpCertificate": "secret presence + certificate metadata on the row",
        "setDefaultConn": "the `default` tag in the card head",
        "saveRotatedToken": "secret presence badge",
        "saveMasterToken": "secret presence badge",
        "removeMasterToken": "secret presence badge",
        "unbindProject": "`config.project_id` — the subtitle and the Unbind row",
        "toggleChatTools": "`has_chat_tools` + `chat_tools_source_id`",
        "runSpExtraction": "the dispatch stamps `config.extraction.last_run_at`",
        "closeSpWizard": "`config.scopes` — the identity line and scope list",
        "closeWizard": "a connection created in step 1 has no card at all yet",
    }

    def test_handlers_that_change_the_row_also_redraw_the_card_list(self, seeded_app):
        page = self._page(seeded_app)
        missing = [
            f"{name} ({why})"
            for name, why in self.REDRAWERS.items()
            if "loadConnections(" not in self._js_function_body(page, name)
        ]
        assert not missing, (
            "these handlers change what the card's ROW says, which the strip "
            "endpoint does not carry — refreshing the strip alone leaves the "
            "card body stale until a hard reload:\n" + "\n".join(f"  {m}" for m in missing)
        )

    def test_delete_redraws_from_the_cached_list_on_purpose(self, seeded_app):
        """The one deliberate exception to the rule above: the deleted row is
        dropped from `_connections` locally, so re-fetching the list to learn
        the same thing would be a round-trip for nothing."""
        body = self._js_function_body(self._page(seeded_app), "deleteConn")
        assert "renderConnList()" in body
        assert "loadConnections(" not in body


class TestRefreshSourcePipelinesBehavior:
    """`refreshSourcePipelines()` executed for real via `node` — the strip
    HTML it writes back into an already-drawn card, from the endpoint's
    payload, without a reload.

    String-matching the wiring (above) proves every handler CALLS it; this
    proves what it does when it runs: the fresh dict wins, the new strip is
    written into the card that is already on screen, and a failed read
    leaves the stale one alone rather than blanking the card.
    """

    _extract_function = staticmethod(TestImportKeboolaConnectionBehavior._extract_function)

    # Minimal DOM shim — this repo carries no jsdom, and what matters here is
    # WHAT gets written WHERE, not HTML parsing.
    _DOM_SHIM = """
class El {
  constructor(cls) {
    this.className = cls; this.textContent = ""; this.removed = false;
    this.inserted = []; this.written = null; this.kids = {};
  }
  set outerHTML(v) { this.written = v; }
  get outerHTML() { return this.written; }
  querySelector(sel) { return this.kids[sel] || null; }
  insertAdjacentHTML(pos, html) { this.inserted.push([pos, html]); }
  remove() { this.removed = true; }
}
"""

    def _run(self, *, fresh: dict, ok: bool = True, break_repaint: bool = False, concurrent: int = 1) -> dict:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fns = "\n".join(
            self._extract_function(tpl, sig)
            for sig in (
                "function _esc(s) {",
                "function _relAge(minutes) {",
                "function _spHeadHtml(row) {",
                "function _spExtractionReady(row) {",
                "function _spRunNowPopoverHtml(row) {",
                "function _pipelineStripHtml(row) {",
                "function _spStateChip(fs, status) {",
                "function _sourceHealth(row) {",
                "function _nextStepHtml(row) {",
                "async function refreshSourcePipelines() {",
                "function _repaintSourceCards() {",
            )
        )
        break_repaint_js = "true" if break_repaint else "false"
        script = f"""
{self._DOM_SHIM}
{fns}

// The page as the admin left it: one card, drawn from a snapshot in which
// nothing was registered and nothing was shared.
let SOURCE_PIPELINES = {{
  "c1": {{"tables": {{"count": 0, "unlinked": 0}}, "sync": {{}},
          "semantic": {{"token": false, "metrics": 0, "terms": 0}},
          "feeds": {{"packages": 0, "groups": 0, "people": 0}}}}
}};
let _connections = [{{"id": "c1", "source_type": "keboola", "config": {{}}}}];
// Declared beside the function in the template, so it is not part of what
// `_extract_function` lifts out.
let _pipelineRefreshInFlight = null;

const card = new El("ds-src");
const head = new El("ds-src__head");
const strip = new El("ds-pipe");
const chip = new El("ds-src__health is-warn");
chip.textContent = "No tables yet";
const acts = new El("ds-src__acts");
const bodyEl = new El("ds-src__body");
bodyEl.hidden = false;  // the admin has this card expanded
// The next-step row the card was drawn with — "these tables are in no data
// package". The refresh has to be able to REMOVE it, because the mutation
// that triggered the refresh is usually the very act that finished the chain.
const nextRow = new El("ds-next");
card.kids = {{".ds-src__head": head, ":scope > .ds-pipe": strip, ":scope > .ds-next": nextRow}};
head.kids = {{".ds-src__health": chip, ".ds-src__acts": acts}};
const breakRepaint = {break_repaint_js};
global.document = {{
  getElementById: (id) => {{
    if (breakRepaint) throw new Error("DOM is gone");
    return id === "ds-conn-c1" ? card : null;
  }},
}};

let fetched = null;
let fetchCount = 0;
global.fetch = async (url, opts) => {{
  fetched = {{ url, opts }};
  fetchCount++;
  await new Promise((res) => setTimeout(res, 5));
  return {{ ok: {str(ok).lower()}, status: {200 if ok else 500},
            json: async () => ({json.dumps(fresh)}) }};
}};

(async () => {{
  const results = await Promise.all(
    Array.from({{ length: {concurrent} }}, () => refreshSourcePipelines()),
  );
  const returned = results[0];
  console.log(JSON.stringify({{
    returned,
    results,
    fetchCount,
    inFlightCleared: _pipelineRefreshInFlight === null,
    fetchedUrl: fetched && fetched.url,
    credentials: fetched && fetched.opts && fetched.opts.credentials,
    stripWritten: strip.written,
    stripRemoved: strip.removed,
    stripsInserted: head.inserted,
    nextWritten: nextRow.written,
    nextRemoved: nextRow.removed,
    chipText: chip.textContent,
    chipClass: chip.className,
    chipRemoved: chip.removed,
    bodyHidden: bodyEl.hidden,
  }}));
}})();
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    _FRESH = {
        "c1": {
            "tables": {"count": 3, "unlinked": 0, "basis": "connection"},
            "sync": {"last_sync": "2026-08-30T10:00:00+00:00", "age_minutes": 5, "errors": 0},
            "semantic": {"token": True, "metrics": 2, "terms": 1},
            "feeds": {"packages": 1, "groups": 1, "people": 4},
        }
    }

    def test_the_card_on_screen_gets_the_fresh_strip(self):
        out = self._run(fresh=self._FRESH)
        written = out["stripWritten"]
        assert written, "the drawn card's strip was never rewritten"
        assert "3 registered" in written
        assert "Add the first tables" not in written
        assert "1 package → 4 people" in written
        assert "Never synced" not in written
        # Rewritten in place — not inserted a second time, not removed.
        assert out["stripsInserted"] == []
        assert out["stripRemoved"] is False

    def test_the_status_word_follows_the_strip(self):
        out = self._run(fresh=self._FRESH)
        assert out["chipText"] == "Healthy"
        assert "is-ok" in out["chipClass"]
        assert out["chipRemoved"] is False

    def test_a_failed_read_keeps_the_stale_strip_rather_than_blanking_it(self):
        out = self._run(fresh=self._FRESH, ok=False)
        assert out["returned"] is False
        assert out["stripWritten"] is None
        assert out["stripRemoved"] is False
        assert out["chipText"] == "No tables yet"

    def test_a_throwing_repaint_is_a_failed_refresh_not_an_escaping_error(self):
        """Two callers await this from inside a `finally` block. An exception
        escaping the repaint would replace whatever error that block was
        already unwinding — so the repaint lives inside the same `try` as the
        read, and a broken DOM is simply `false`."""
        out = self._run(fresh=self._FRESH, break_repaint=True)
        assert out["returned"] is False
        assert out["inFlightCleared"] is True

    def test_concurrent_callers_share_one_read(self):
        """A wizard exit reaches this from several places within a tick. Two
        overlapping reads resolve last-response-wins, and the loser can be the
        older snapshot — the exact staleness this function removes."""
        out = self._run(fresh=self._FRESH, concurrent=3)
        assert out["fetchCount"] == 1
        assert out["results"] == [True, True, True]

    def test_a_finished_chain_takes_the_next_step_row_with_it(self):
        """The card was drawn with "these tables are in no data package". The
        wizard that just bundled and shared them is what triggered this
        refresh, so the row has to GO — a next step still demanding the move
        the admin just made is worse than no next step at all."""
        out = self._run(fresh=self._FRESH)
        assert out["nextRemoved"] is True
        assert out["nextWritten"] is None


class TestSharePointShardPlanControl:
    """ "Parallel crawl — preview shards" (2026-09-03 auto-parallel-crawl
    design §4.7) — the read-only front end for `GET .../shard-plan`, the
    successor to the "Split this site" control below. Same "plain markup
    assertion is enough" posture: the endpoint itself is covered by
    tests/test_admin_sharepoint.py."""

    def test_the_page_ships_the_shard_plan_control_and_its_handlers(self, seeded_app, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        c.cookies.set("access_token", token)
        try:
            resp = c.get("/_legacy/admin/data-sources", headers={"Accept": "text/html"})
        finally:
            c.cookies.clear()
            _reset_ephemeral_key_for_tests()
        assert resp.status_code == 200, resp.text
        body = resp.text

        assert "js/admin/data_sources_page.js" in body
        from pathlib import Path

        script = Path("app/web/static/js/admin/data_sources_page.js").read_text(encoding="utf-8")
        assert "Parallel crawl" in script
        assert "toggleSpShardPlanRow" in script
        assert "previewShardPlan" in script
        assert "/shard-plan" in script
        # The legacy manual-split control is kept, reachable only via an
        # explicit deprecated link — never deleted, its own endpoints still
        # exist.
        assert "Split into N connections (deprecated)" in script
        assert "toggleSpSplitRow" in script

    def test_the_shard_plan_preview_renders_per_scope_errors_in_both_modes(self):
        from pathlib import Path

        script = Path("app/web/static/js/admin/data_sources_page.js").read_text(encoding="utf-8")
        render = script[script.index("function _renderShardPlan") : script.index('/* "Split this site"')]

        assert render.count("scopeErrorsHtml") >= 3
        assert "plan.scope_errors" in render

    def test_every_function_using_scope_errors_html_defines_it(self):
        import re
        from pathlib import Path

        script = Path("app/web/static/js/admin/data_sources_page.js").read_text(encoding="utf-8")
        chunks = re.split(r"(?m)^(?:async )?function ", script)
        for chunk in chunks:
            if "${scopeErrorsHtml}" in chunk:
                assert "const scopeErrorsHtml" in chunk, chunk.split("(")[0]


class TestSharePointSplitControl:
    """The "Split this site" control on the SharePoint connection card (see
    `app.api.admin_sharepoint` split-plan/splits) — **deprecated**, kept as
    the migration-window escape hatch behind the "Legacy" link the
    shard-plan control above renders. The page's JS renders it directly
    into the HTML response, so a plain markup assertion is enough; the
    endpoints themselves are covered by tests/test_admin_sharepoint.py."""

    def test_the_page_ships_the_split_control_and_its_handlers(self, seeded_app, monkeypatch):
        from cryptography.fernet import Fernet

        from app.secrets_vault import _reset_ephemeral_key_for_tests

        monkeypatch.setenv("AGNES_VAULT_KEY", Fernet.generate_key().decode())
        _reset_ephemeral_key_for_tests()
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        c.cookies.set("access_token", token)
        try:
            resp = c.get("/_legacy/admin/data-sources", headers={"Accept": "text/html"})
        finally:
            c.cookies.clear()
            _reset_ephemeral_key_for_tests()
        assert resp.status_code == 200, resp.text
        body = resp.text

        # The card is drawn by the page's externalized script (#2146 moved
        # the inline JS out) and styled by its externalized stylesheet (the
        # three inline <style> blocks moved into css/ds_page.css so the
        # data-package builder can load them too). The page must load both,
        # and each must carry its half of the control. Asserting the CSS
        # SELECTOR against the response text is what this line used to do,
        # which only ever proved the stylesheet mentioned the class — and
        # silently stopped proving even that once the stylesheet moved out.
        assert "js/admin/data_sources_page.js" in body
        assert "css/ds_page.css" in body
        from pathlib import Path

        assert ".ds-sp-split-table" in Path("app/web/static/css/ds_page.css").read_text(encoding="utf-8")

        script = Path("app/web/static/js/admin/data_sources_page.js").read_text(encoding="utf-8")
        # No standalone "Split this site…" button remains — it is reachable
        # only via the shard-plan control's "Legacy" link now.
        assert "toggleSpSplitRow" in script
        # The preview/apply calls, hitting the exact endpoints this feature adds.
        assert "previewSpSplit" in script
        assert "applySpSplit" in script
        assert "/split-plan?" in script
        assert "/splits`" in script
        # Collection-routing controls (default shared, explicit target, or
        # the old per-folder opt-in) — same three options the server's
        # SplitApplyBody accepts.
        assert "ds-sp-split-collection-id-" in script
        assert "ds-sp-split-collection-name-" in script
        assert "ds-sp-split-per-folder-" in script
        assert "target_collection_id" in script
        assert "per_folder_collections" in script


class TestSharePointStateChipLadder:
    """`_spStateChip` — the SharePoint card's one status word (source-card
    redesign §2.1), executed under node against the real page source.

    Issue #2595: this ladder's only healthy rung read
    `st.last_completed && st.next_run_at`, and `next_run_at` is `null`
    whenever the instance-wide sweep (`extraction.schedule`, shipped EMPTY in
    config/instance.yaml.example) is unconfigured or this connection's own
    cadence is `off`. On a stock instance the rung was unreachable, so EVERY
    SharePoint connection fell through to "Never run" — reported on one with
    292 279 files indexed and an 805 143-fact graph built out of them.

    The whole ladder is pinned here, not just the regression: a fix that
    makes every card read "Up to date" would be worse than the bug, so the
    severity order (certificate → failed → stalled → provider limit →
    running → queued → needs attention → up to date → never run) is asserted
    rung by rung.
    """

    _FS = {
        "certificate": {"origin": "vault", "status": "ok"},
        "identity": {"groups_matched": 1, "collections_no_group": 0, "collections_total": 1, "group_names": ["G"]},
        "last_crawl": None,
    }
    _DONE_RUN = {"id": "er_1", "outcome": "done", "stored_status": "done", "files_done": 292279}

    def _chip(self, *, fs_overrides=None, status="null") -> dict:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fns = "\n".join(
            TestSharePointSourceCardRendering._extract_function(tpl, sig)
            for sig in ("function _spStateChip(fs, status) {",)
        )
        fs = {**self._FS, **(fs_overrides or {})}
        script = f"""
{fns}
const fs = {json.dumps(fs)};
console.log(JSON.stringify(_spStateChip(fs, {status})));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    # -- the regression itself -------------------------------------------

    def test_completed_crawl_without_a_schedule_is_up_to_date_not_never_run(self):
        """#2595. The EXACT reported shape: a finished crawl, nothing
        running, nothing failed, and `next_run_at: null` because the
        instance-wide sweep is unconfigured (the shipped default)."""
        import json

        status = json.dumps(
            {
                "last_completed": self._DONE_RUN,
                "running": None,
                "last_failed": None,
                "crawl_job": None,
                "facts_pending_documents": 0,
                "facts_pass_running": False,
                "next_run_at": None,
            }
        )
        chip = self._chip(status=status)
        assert chip == {"tone": "is-ok", "label": "Up to date"}

    def test_completed_crawl_with_a_schedule_is_still_up_to_date(self):
        """The rung that DID work keeps working — a configured sweep must not
        regress into a different word."""
        import json

        status = json.dumps(
            {
                "last_completed": self._DONE_RUN,
                "running": None,
                "last_failed": None,
                "next_run_at": "2026-09-17T12:00:00+00:00",
            }
        )
        assert self._chip(status=status) == {"tone": "is-ok", "label": "Up to date"}

    # -- the first paint, before any poll has landed ----------------------

    def test_first_paint_reads_the_server_rendered_last_crawl(self):
        """`status` is `null` until the first `…/extraction/status` poll
        lands. The server already knows this connection has run — the card is
        server-rendered, which is how the reporter read it — so the chip must
        not claim otherwise for the seconds (or, on a hidden tab, minutes)
        before the poll."""
        chip = self._chip(
            fs_overrides={
                "last_crawl": {
                    "id": "er_1",
                    "status": "done",
                    "started_at": "2026-09-17T05:00:00+00:00",
                    "finished_at": "2026-09-17T06:00:00+00:00",
                    "checkpoint_at": "2026-09-17T06:00:00+00:00",
                    "files_done": 292279,
                }
            }
        )
        assert chip == {"tone": "is-ok", "label": "Up to date"}

    def test_first_paint_says_failed_when_the_last_crawl_failed(self):
        """A seed is not a free pass to "Up to date" — the three outcomes
        stay tellable apart before the poll, exactly as they are after it."""
        chip = self._chip(fs_overrides={"last_crawl": {"id": "er_1", "status": "failed"}})
        assert chip == {"tone": "is-err", "label": "Failed"}

    def test_first_paint_says_running_when_a_crawl_is_open(self):
        chip = self._chip(fs_overrides={"last_crawl": {"id": "er_1", "status": "running"}})
        assert chip["label"] == "Running"

    def test_first_paint_with_no_run_at_all_still_says_never_run(self):
        """ "Never run" must remain sayable and must still mean it."""
        assert self._chip() == {"tone": "is-muted", "label": "Never run"}

    def test_the_live_poll_overrides_the_seed(self):
        """Once the poll lands it is the only source read: a seed saying
        `failed` must not survive a status that says a new run is going."""
        import json

        status = json.dumps({"running": {"id": "er_2", "outcome": "running"}, "last_failed": None})
        chip = self._chip(fs_overrides={"last_crawl": {"id": "er_1", "status": "failed"}}, status=status)
        assert chip["label"] == "Running"

    # -- severity order, rung by rung ------------------------------------

    def test_an_expired_certificate_outranks_a_completed_crawl(self):
        import json

        status = json.dumps({"last_completed": self._DONE_RUN, "next_run_at": None})
        chip = self._chip(fs_overrides={"certificate": {"status": "expired"}}, status=status)
        assert chip == {"tone": "is-err", "label": "Certificate expired"}

    def test_a_failed_run_outranks_a_completed_one(self):
        import json

        status = json.dumps(
            {"last_completed": self._DONE_RUN, "last_failed": {"id": "er_2"}, "running": None, "next_run_at": None}
        )
        assert self._chip(status=status) == {"tone": "is-err", "label": "Failed"}

    def test_a_stalled_run_outranks_a_completed_one(self):
        import json

        status = json.dumps(
            {"last_completed": self._DONE_RUN, "running": {"id": "er_2", "outcome": "stalled"}, "next_run_at": None}
        )
        assert self._chip(status=status) == {"tone": "is-warn", "label": "Stalled"}

    def test_a_live_run_the_server_called_failed_reads_failed_not_running(self):
        """#2623 review. `_derived_outcome` can call a row FAILED while it is
        still filed under `running` (its owning job failed before the run was
        finalized). The ladder used to special-case only `stalled` and then
        treat any `st.running` as Running, so the chip drew a live blue
        "Running" beside a `Last run` tile that had already gone red off the
        same derived outcome — one card, two verdicts."""
        import json

        status = json.dumps(
            {
                "running": {"id": "er_2", "outcome": "failed", "stored_status": "running"},
                "last_failed": None,
                "next_run_at": None,
            }
        )
        assert self._chip(status=status) == {"tone": "is-err", "label": "Failed"}

    def test_first_paint_says_stalled_when_the_server_derived_it(self):
        """The seed speaks the same vocabulary as the poll: a row stored
        `running` whose checkpoint has gone quiet arrives as `stalled`
        (`_crawl_liveness_status`), and must not draw a live chip."""
        chip = self._chip(fs_overrides={"last_crawl": {"id": "er_1", "status": "stalled", "stored_status": "running"}})
        assert chip == {"tone": "is-warn", "label": "Stalled"}

    def test_a_provider_limit_outranks_a_completed_crawl(self):
        import json

        status = json.dumps({"last_completed": self._DONE_RUN, "provider_limit": {"id": "c1"}, "next_run_at": None})
        assert self._chip(status=status)["label"] == "Paused — provider limit"

    def test_a_queued_job_outranks_a_completed_crawl(self):
        import json

        status = json.dumps({"last_completed": self._DONE_RUN, "crawl_job": {"id": "j1"}, "next_run_at": None})
        assert self._chip(status=status) == {"tone": "is-info", "label": "Queued"}

    def test_needs_attention_outranks_a_completed_crawl(self):
        """An ungranted scope collection is invisible to everyone — that
        stays the louder signal, unchanged by #2595."""
        import json

        status = json.dumps({"last_completed": self._DONE_RUN, "next_run_at": None})
        chip = self._chip(
            fs_overrides={
                "identity": {
                    "groups_matched": 0,
                    "collections_no_group": 2,
                    "collections_total": 2,
                    "group_names": [],
                }
            },
            status=status,
        )
        assert chip == {"tone": "is-warn", "label": "Needs attention"}

    def test_pending_facts_with_no_pass_running_still_needs_attention(self):
        import json

        status = json.dumps(
            {
                "last_completed": self._DONE_RUN,
                "facts_pending_documents": 40,
                "facts_pass_running": False,
                "next_run_at": None,
            }
        )
        assert self._chip(status=status) == {"tone": "is-warn", "label": "Needs attention"}


class TestSharePointLastRunTile:
    """`_spLastRunTile` — the head's `Last run` cell (issue #2595), the file
    source's answer to every other card's "Sync ✓ 6 min ago".

    ONE formatter for two callers (the server-rendered first paint and the
    live poll), so a run can never be worded two ways on one card."""

    def _tile(self, last_crawl, *, now_iso: str = "2026-09-17T12:00:00Z") -> dict:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fns = "\n".join(
            TestSharePointSourceCardRendering._extract_function(tpl, sig)
            for sig in ("function _relAge(minutes) {", "function _spLastRunTile(lastCrawl) {")
        )
        script = f"""
{fns}
// Pin the reader's clock: a relative age asserted against the real one is a
// test that fails at midnight.
const _FIXED_NOW = new Date({json.dumps(now_iso)}).getTime();
Date.now = () => _FIXED_NOW;
console.log(JSON.stringify(_spLastRunTile({json.dumps(last_crawl)})));
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    def test_never_run_says_so(self):
        tile = self._tile(None)
        assert tile["text"] == "never"
        assert tile["tone"] == "is-warn"

    def test_a_finished_run_prints_its_relative_age_with_a_check(self):
        tile = self._tile(
            {"status": "done", "started_at": "2026-09-17T10:00:00Z", "finished_at": "2026-09-17T11:54:00Z"}
        )
        assert tile["text"] == "✓ 6 min ago"
        assert tile["tone"] == "is-ok"
        assert tile["title"]  # the absolute timestamp the relative age rounds

    def test_an_interrupted_run_is_still_a_run(self):
        """`interrupted` is an outcome, not a failure — the crawl ingested
        what it ingested and the next run resumes. It reads like a
        completion here, same as `last_completed` treats it."""
        tile = self._tile({"status": "interrupted", "finished_at": "2026-09-17T09:00:00Z"})
        assert tile["text"] == "✓ 3 h ago"
        assert tile["tone"] == "is-ok"

    def test_a_live_run_says_running_now_and_invents_no_finish(self):
        tile = self._tile({"status": "running", "started_at": "2026-09-17T11:00:00Z", "finished_at": None})
        assert tile["text"] == "running now"
        assert tile["tone"] == ""

    def test_a_failed_run_is_err_toned(self):
        tile = self._tile({"status": "failed", "finished_at": "2026-09-16T12:00:00Z"})
        assert tile["text"] == "1 day ago"
        assert tile["tone"] == "is-err"
        assert "Failed" in tile["title"]

    def test_a_stalled_run_reports_when_it_last_moved(self):
        """`stalled` is the poll's DERIVED verdict on a row still stored as
        `running`. Neither "running now" (it is not moving) nor "✓" (nothing
        finished) — the honest cell is its last checkpoint."""
        tile = self._tile(
            {"status": "stalled", "started_at": "2026-09-17T08:00:00Z", "checkpoint_at": "2026-09-17T10:00:00Z"}
        )
        assert tile["text"] == "2 h ago"
        assert tile["tone"] == "is-warn"
        assert "No checkpoint since" in tile["title"]

    def test_a_run_with_no_finish_falls_back_to_its_checkpoint_then_its_start(self):
        assert self._tile({"status": "done", "checkpoint_at": "2026-09-17T11:00:00Z"})["text"] == "✓ 1 h ago"
        assert self._tile({"status": "done", "started_at": "2026-09-17T11:00:00Z"})["text"] == "✓ 1 h ago"

    def test_an_unparseable_timestamp_says_unknown_rather_than_guessing(self):
        assert self._tile({"status": "done", "finished_at": "not-a-date"})["text"] == "unknown"


class TestTheLedeNamesEveryConnectorType:
    """TCRD-347 item 17: the page's lede only named two of the seven
    connector types the picker actually offers (keboola, bigquery,
    snowflake, databricks, jira, local/csv, sharepoint — see CONNECTOR in
    admin/data_sources_page.js)."""

    def test_every_connector_type_is_named(self, seeded_app):
        body = fetch_admin_data_sources_page(seeded_app)
        for name in ("Keboola", "BigQuery", "Snowflake", "Databricks", "Jira", "SharePoint"):
            assert name in body, f"lede missing {name}"
        assert "CSV" in body or "csv" in body


class TestFinishWizardStripsTheAddParam:
    """TCRD-347 item 4: `finishWizard()` reloaded the Snowflake wizard with
    `window.location.reload()`, which keeps the current query string — so
    re-entering via `?add=1` (the deep link honoured further down this
    file) reopened an empty wizard on top of the page the admin had just
    finished adding a source to."""

    @staticmethod
    def _extract_function(tpl: str, signature: str) -> str:
        start = tpl.index(signature)
        depth = 0
        started = False
        for i in range(start, len(tpl)):
            ch = tpl[i]
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    return tpl[start : i + 1]
        raise AssertionError(f"unbalanced braces extracting {signature!r}")

    def _run(self, href: str, wizard_source: str) -> dict:
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fn = self._extract_function(tpl, "async function finishWizard() {")
        script = f"""
const calls = {{ replace: [], reload: 0 }};
async function closeWizard() {{}}
let _wizardSource = {json.dumps(wizard_source)};
const window = {{
  location: {{
    href: {json.dumps(href)},
    replace: (url) => {{ calls.replace.push(url); }},
    reload: () => {{ calls.reload += 1; }},
  }},
}};
{fn}
finishWizard().then(() => {{ console.log(JSON.stringify(calls)); }});
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    def test_add_param_is_stripped_before_reload(self):
        calls = self._run("https://example.com/admin/data-sources?add=1", "snowflake")
        assert calls["reload"] == 0
        assert len(calls["replace"]) == 1
        assert "add=1" not in calls["replace"][0]
        assert calls["replace"][0] == "https://example.com/admin/data-sources"

    def test_no_add_param_still_reloads_plainly(self):
        calls = self._run("https://example.com/admin/data-sources", "snowflake")
        assert calls["reload"] == 1
        assert calls["replace"] == []

    def test_other_wizard_sources_do_not_reload_at_all(self):
        calls = self._run("https://example.com/admin/data-sources?add=1", "keboola")
        assert calls["reload"] == 0
        assert calls["replace"] == []


class TestSharePointTestConnectionSitesSelected:
    """#2952: "Test connection" on a SharePoint connection whose app
    registration holds only `Sites.Selected` showed a red failure — Graph
    403s every site enumeration for that permission, and `testSpConn` read
    the unscoped tree's `sharepoint_discovery_forbidden` as a broken
    connection although the token exchange (what the test proves) had
    succeeded. Executed for real via `node` with a stubbed `fetch`."""

    @staticmethod
    def _extract_function(tpl: str, signature: str) -> str:
        start = tpl.index(signature)
        depth = 0
        started = False
        for i in range(start, len(tpl)):
            ch = tpl[i]
            if ch == "{":
                depth += 1
                started = True
            elif ch == "}":
                depth -= 1
                if started and depth == 0:
                    return tpl[start : i + 1]
        raise AssertionError(f"unbalanced braces extracting {signature!r}")

    _FORBIDDEN = {
        "detail": {
            "error": "sharepoint_discovery_forbidden",
            "message": "Graph refused to list sites (HTTP 403).",
        }
    }

    def _run(self, *, manual_sites: list, responses: dict) -> dict:
        """`responses` maps a URL suffix (after the connection base) to
        `[status, json]`; returns the result element and the URLs fetched."""
        import json
        import subprocess
        import tempfile
        from pathlib import Path

        tpl = _ds_page_source.page_source()
        fns = "\n".join(
            self._extract_function(tpl, sig)
            for sig in (
                "async function testSpConn(id) {",
                "async function _testSpSitesSelected(id, base, resultEl) {",
            )
        )
        script = f"""
{fns}

const resultEl = {{ className: "", textContent: "" }};
global.document = {{ getElementById: () => resultEl }};
function setSourceOpen() {{}}
let _connections = [{{ id: "sp-1", config: {{ manual_sites: {json.dumps(manual_sites)} }} }}];
const responses = {json.dumps(responses)};
const base = "/api/admin/sharepoint/connections/sp-1";
const fetched = [];
global.fetch = async (url) => {{
  fetched.push(url);
  const [status, body] = responses[url.slice(base.length)] || [500, {{}}];
  return {{ ok: status < 400, status, json: async () => body }};
}};

(async () => {{
  await testSpConn("sp-1");
  console.log(JSON.stringify({{ cls: resultEl.className, text: resultEl.textContent, fetched }}));
}})();
"""
        with tempfile.NamedTemporaryFile("w", suffix=".mjs", delete=False) as f:
            f.write(script)
            path = f.name
        try:
            proc = subprocess.run(["node", path], capture_output=True, text=True)
        finally:
            Path(path).unlink(missing_ok=True)
        if proc.returncode == 127:
            pytest.skip("node unavailable")
        assert proc.returncode == 0, proc.stdout + proc.stderr
        return json.loads(proc.stdout)

    _CERT_OK = [200, {"certificate": {"thumbprint": "abc"}}]
    _NO_SCOPES = [200, {"items": []}]
    _DRIVES_OK = [200, {"level": "drives", "items": []}]
    _NOT_GRANTED = [502, {"detail": {"error": "sharepoint_site_not_granted", "message": "no grant"}}]

    def _base(self, **extra):
        return {"/certificate": self._CERT_OK, "/tree": [502, self._FORBIDDEN], "/scopes": self._NO_SCOPES, **extra}

    def test_discovery_forbidden_without_saved_sites_is_a_success(self):
        out = self._run(manual_sites=[], responses=self._base())
        assert out["cls"] == "ds-conn-test-result show ok"
        assert out["text"].startswith("✓ Connected — token authenticated")
        assert "Sites.Selected" in out["text"]

    def test_discovery_forbidden_probes_each_saved_site(self):
        out = self._run(
            manual_sites=[{"id": "host,a,b", "name": "Finance"}, {"id": "host,c,d", "name": "HR"}],
            responses=self._base(**{
                "/tree?site_id=host%2Ca%2Cb": self._DRIVES_OK,
                "/tree?site_id=host%2Cc%2Cd": self._DRIVES_OK,
            }),
        )
        assert out["cls"] == "ds-conn-test-result show ok"
        assert "2 of 2 saved sites reachable" in out["text"]
        assert len(out["fetched"]) == 5

    def test_site_scopes_are_probed_too_and_deduplicated(self):
        """Devin on #2955: a site confirmed as a scope while discovery still
        worked is in `config.scopes`, not `manual_sites` — a revoked grant on
        it must not pass as green. Folder/library scopes carry no site id and
        are reported as not checked, never silently counted."""
        out = self._run(
            manual_sites=[{"id": "host,a,b", "name": "Finance"}],
            responses=self._base(**{
                "/scopes": [200, {"items": [
                    {"source_scope_id": "host,a,b", "display_path": "Finance"},
                    {"source_scope_id": "host,e,f", "display_path": "Legal"},
                    {"source_scope_id": "01ABCFOLDER", "display_path": "Legal/Contracts"},
                ]}],
                "/tree?site_id=host%2Ca%2Cb": self._DRIVES_OK,
                "/tree?site_id=host%2Ce%2Cf": self._NOT_GRANTED,
            }),
        )
        assert out["cls"] == "ds-conn-test-result show warn"
        assert "1 of 2 saved sites reachable" in out["text"]
        assert "No grant on: Legal." in out["text"]
        assert "1 folder/library scope not checked" in out["text"]
        assert sum("site_id=host%2Ca%2Cb" in u for u in out["fetched"]) == 1

    def test_an_ungranted_saved_site_is_a_warning_naming_it(self):
        out = self._run(
            manual_sites=[{"id": "host,a,b", "name": "Finance"}, {"id": "host,c,d", "name": "HR"}],
            responses=self._base(**{
                "/tree?site_id=host%2Ca%2Cb": self._DRIVES_OK,
                "/tree?site_id=host%2Cc%2Cd": self._NOT_GRANTED,
            }),
        )
        assert out["cls"] == "ds-conn-test-result show warn"
        assert "1 of 2 saved sites reachable" in out["text"]
        assert "HR" in out["text"] and "Finance" not in out["text"]

    def test_an_outage_on_a_saved_site_fails_rather_than_warning(self):
        """Devin on #2955: only a typed missing grant is a warning — a 429 or
        an outage while listing a site's drives must fail the test."""
        out = self._run(
            manual_sites=[{"id": "host,a,b", "name": "Finance"}],
            responses=self._base(**{
                "/tree?site_id=host%2Ca%2Cb": [502, {"detail": {
                    "error": "sharepoint_graph_error", "message": "HTTP 429 throttled"}}],
            }),
        )
        assert out["cls"] == "ds-conn-test-result show fail"
        assert out["text"] == "✗ Checking Finance failed: HTTP 429 throttled"

    def test_unreadable_scopes_fail(self):
        out = self._run(manual_sites=[], responses=self._base(**{"/scopes": [500, {}]}))
        assert out["cls"] == "ds-conn-test-result show fail"
        assert "Could not read saved scopes" in out["text"]

    def test_other_tree_errors_still_fail(self):
        out = self._run(
            manual_sites=[],
            responses={
                "/certificate": self._CERT_OK,
                "/tree": [502, {"detail": {"error": "sharepoint_graph_error", "message": "token rejected"}}],
            },
        )
        assert out["cls"] == "ds-conn-test-result show fail"
        assert out["text"] == "✗ token rejected"

    def test_enumerable_tenant_is_unchanged(self):
        out = self._run(
            manual_sites=[],
            responses={"/certificate": self._CERT_OK, "/tree": [200, {"level": "sites", "items": [{}, {}]}]},
        )
        assert out["cls"] == "ds-conn-test-result show ok"
        assert out["text"] == "✓ Connected — 2 sites reachable"
