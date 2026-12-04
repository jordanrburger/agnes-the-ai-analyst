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
        resp = c.get("/admin/data-sources", headers=_auth(token))
        assert resp.status_code == 403

    def test_unauthenticated_redirects(self, seeded_app):
        c = seeded_app["client"]
        resp = c.get("/admin/data-sources", follow_redirects=False)
        assert resp.status_code in (302, 303, 307)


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

        from app.web.source_state import source_pipelines
        from src.repositories import source_connections_repo

        conn_id = f"probe-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"Pipeline Probe {conn_id[-4:]}",
            source_type="keboola",
            config={"stack_url": "https://connection.keboola.com"},
        )
        try:
            strips = source_pipelines()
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

        from app.web.source_state import source_pipelines
        from src.repositories import source_connections_repo

        conn_id = f"bqprobe-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"BQ Probe {conn_id[-4:]}",
            source_type="bigquery",
            config={"project_id": "acme-warehouse"},
        )
        try:
            cells = source_pipelines()[conn_id]
            assert "semantic" not in cells
            assert {"tables", "sync", "feeds"}.issubset(cells)
        finally:
            source_connections_repo().delete(conn_id)

    def test_a_registered_table_is_attributed_to_its_connection(self, seeded_app):
        import uuid

        from app.web.source_state import source_pipelines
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
            cells = source_pipelines()[conn_id]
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

        from app.web.source_state import source_pipelines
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
            cells = source_pipelines()[conn_id]
            assert cells["semantic"]["metrics"] == 1
            assert cells["semantic"]["terms"] == 1
        finally:
            source_connections_repo().delete(conn_id)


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

        from app.web.source_state import source_inventory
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
            inv = source_inventory()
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

        from app.web.source_state import source_inventory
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
            inv = source_inventory()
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

        from app.web.source_state import source_inventory
        from src.repositories import source_connections_repo

        conn_id = f"bqreal-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"BQ Real {conn_id[-4:]}",
            source_type="bigquery",
            config={"project_id": "acme-warehouse"},
        )
        try:
            inv = source_inventory()
            assert conn_id in inv["pipelines"]
            assert not [d for d in inv["derived"] if d["source_type"] == "bigquery"]
        finally:
            source_connections_repo().delete(conn_id)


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

        from app.web.source_state import source_inventory
        from src.repositories import source_connections_repo

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={"tenant_id": "t1", "client_id": "c1"},
        )
        try:
            inv = source_inventory(user={"id": "admin1", "email": "admin@test.com"})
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
            from app.web.source_state import source_inventory

            fs = source_inventory()["pipelines"][conn_id]["file_source"]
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

        from app.web.source_state import source_inventory
        from src.repositories import source_connections_repo

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={"tenant_id": "t1", "client_id": "c1"},
        )
        try:
            inv = source_inventory()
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

        from app.web.source_state import source_inventory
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
            inv = source_inventory()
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

        from app.web.source_state import source_inventory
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
            inv = source_inventory()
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

        from app.web.source_state import source_inventory
        from src.repositories import source_connections_repo

        monkeypatch.setenv("AGNES_SHAREPOINT_ENABLED", "true")
        monkeypatch.setenv("AGNES_GRAPH_ENABLED", "0")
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
                return source_inventory()["pipelines"][conn_id]["file_source"]["schedule"]["in_agnes"]

            g = _gate()
            assert g["facts_extraction_ready"] is False
            assert g["facts_extraction_unready_switch"] == "extraction.facts.enabled"

            configured["extraction"] = {"facts": {"enabled": True}}
            g = _gate()
            assert g["facts_extraction_ready"] is False
            assert g["facts_extraction_unready_switch"] == "graph.enabled"

            monkeypatch.setenv("AGNES_GRAPH_ENABLED", "1")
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

        from app.web.source_state import source_inventory
        from src.repositories import source_connections_repo

        conn_id = f"sp-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name="Corp SharePoint",
            source_type="sharepoint",
            config={},
        )
        try:
            inv = source_inventory()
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

        from app.web.source_state import source_inventory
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
            cert = source_inventory()["pipelines"][conn_id]["file_source"]["certificate"]
            assert cert["error"] is None, f"a resolvable vault credential must not report an error: {cert}"
            assert cert["origin"] == "vault"
            assert cert["set_at"] and cert["set_at"].startswith("2026-08-20T12:00:00")
            assert "-----BEGIN PRIVATE KEY-----" not in str(cert)
        finally:
            source_connections_repo().delete(conn_id)

    def test_certificate_row_never_carries_the_value(self, seeded_app, monkeypatch):
        import uuid

        from app.web.source_state import source_inventory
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
            inv = source_inventory()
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

        from app.web.source_state import source_inventory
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
            inv = source_inventory()
            cert_cell = inv["pipelines"][conn_id]["file_source"]["certificate"]
            assert cert_cell["origin"] == "env"  # settings-resolution field, unaffected
            assert cert_cell["subject"] == "CN=agnes-test"
            assert cert_cell["issuer"] == "CN=agnes-test"
            assert cert_cell["status"] == "ok"
            assert cert_cell["thumbprint_x5t"]
            assert "-----BEGIN PRIVATE KEY-----" not in str(cert_cell)
        finally:
            source_connections_repo().delete(conn_id)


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
        from app.web.source_state import source_pipelines

        resp = self._get(seeded_app, seeded_app["admin_token"])
        assert resp.status_code == 200
        assert set(resp.json()) == set(source_pipelines())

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

    def test_a_drive_connection_carries_its_sync_record_and_no_table_next_step(self, seeded_app):
        import uuid

        from src.repositories import source_connections_repo

        conn_id = f"drive-{uuid.uuid4().hex[:8]}"
        source_connections_repo().create(
            id=conn_id,
            name=f"Drive {conn_id[-4:]}",
            source_type="google_drive",
            config={
                "folder_id": "F" * 12,
                "collection_id": "gone",
                "recursive": True,
                "sync": {
                    "last_run_at": "2026-11-25T10:00:00+00:00",
                    "last_error": "3 of 12 stored documents under p are missing from the listing. Nothing was deleted. Check.",
                    "last_result": {"added": 1, "updated": 0, "unchanged": 4, "deleted": 0, "failed_count": 0},
                },
            },
        )
        try:
            body = self._get(seeded_app, seeded_app["admin_token"]).json()
            assert body["google_drive_available"] is False
            card = next(s for s in body["sources"] if s["id"] == conn_id)
            cell = card["drive_sync"]
            assert cell["folder_id"] == "F" * 12
            assert cell["recursive"] is True
            assert cell["schedule"] == "every 6h"
            assert cell["collection_name"] is None
            assert cell["deletion_refused"] is True
            assert cell["last_result"]["unchanged"] == 4
            assert card["feeds"]["next"] is None
            assert card["file_source"] is None
            refused = seeded_app["client"].post(
                "/api/admin/source-connections",
                json={
                    "name": "Drive refused",
                    "source_type": "google_drive",
                    "config": {"folder_id": "F" * 12, "collection_id": "gone"},
                },
                headers=_auth(seeded_app["admin_token"]),
            )
            assert refused.status_code == 501
        finally:
            source_connections_repo().delete(conn_id)

    def test_derived_rows_come_after_connection_rows(self, seeded_app, monkeypatch):
        import app.web.source_state as source_state

        monkeypatch.setattr(
            source_state,
            "source_inventory",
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
                "content_sync": {"synced_at": "2026-11-02T09:46:36+00:00", "drives": 2},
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
            "content_sync": {"synced_at": "2026-11-02T09:46:36+00:00", "drives": 2},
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
                "certificate_pem": None,
                "filename": None,
            },
            "last_run": None,
        }

    def test_non_admin_is_refused(self, seeded_app):
        assert self._get(seeded_app, seeded_app["analyst_token"]).status_code == 403
