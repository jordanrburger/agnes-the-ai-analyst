"""Admin API contract for source_type='databricks' rows.

Two modes are registrable: 'materialized' (scheduler runs the SQL on the
warehouse and distributes a parquet, with the full-table SQL server-generated
when the admin supplies bucket+source_table only) and 'remote' (nothing syncs;
the analyst's statement ships to the warehouse per query). 'local' stays
rejected — no extractor would ever populate it.

Shares the seeded_app fixture; the freshly-bootstrapped test instance has
data_source.type='local', so _validate_source_type_configured stays
permissive (bootstrap-friendliness path) and no databricks config block is
needed to exercise the register-time shape rules."""


def _auth(token):
    return {"Authorization": f"Bearer {token}"}


def _payload(**overrides):
    p = {
        "name": "dbx_orders",
        "source_type": "databricks",
        "query_mode": "materialized",
        "source_query": "SELECT o_date, MEASURE(`Total Revenue`) FROM `main`.`sales`.`kpis` GROUP BY o_date",
        "sync_schedule": "every 6h",
    }
    p.update(overrides)
    return p


def test_register_materialized_with_custom_sql(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post("/api/admin/register-table", json=_payload(), headers=_auth(token))
    assert r.status_code in (200, 201), r.text

    listed = c.get("/api/admin/registry", headers=_auth(token)).json()
    row = next(t for t in listed["tables"] if t["name"] == "dbx_orders")
    assert row["source_type"] == "databricks"
    assert row["query_mode"] == "materialized"
    assert "MEASURE" in row["source_query"]


def test_register_rejects_local_mode(seeded_app):
    """'local' would create a registry row nothing can ever populate: there is
    no Databricks extractor subprocess, only the materialize pass and the
    per-query warehouse path."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/admin/register-table",
        json=_payload(name="dbx_local", query_mode="local", source_query=None),
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text
    assert "materialized" in r.text


def test_register_remote_needs_bucket_and_source_table(seeded_app):
    """A remote row carries no SQL — bucket+source_table are what a bare
    reference to it gets rewritten into."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/admin/register-table",
        json=_payload(name="dbx_remote_bad", query_mode="remote", source_query=None, bucket=None),
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text
    assert "bucket" in r.text


def test_register_remote_row_stores_no_source_query(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/admin/register-table",
        json=_payload(
            name="dbx_remote",
            query_mode="remote",
            source_query=None,
            bucket="sales",
            source_table="orders_raw",
        ),
        headers=_auth(token),
    )
    assert r.status_code in (200, 201), r.text
    listed = c.get("/api/admin/registry", headers=_auth(token)).json()
    row = next(t for t in listed["tables"] if t["name"] == "dbx_remote")
    assert row["query_mode"] == "remote"
    assert not row.get("source_query")


def test_register_server_generates_full_table_sql_from_dotted_bucket(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/admin/register-table",
        json=_payload(name="dbx_full", source_query=None, bucket="main.sales", source_table="orders"),
        headers=_auth(token),
    )
    assert r.status_code in (200, 201), r.text
    listed = c.get("/api/admin/registry", headers=_auth(token)).json()
    row = next(t for t in listed["tables"] if t["name"] == "dbx_full")
    assert row["source_query"] == "SELECT * FROM `main`.`sales`.`orders`"


def test_register_without_sql_or_table_is_422_with_hint(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/admin/register-table",
        json=_payload(name="dbx_nothing", source_query=None),
        headers=_auth(token),
    )
    assert r.status_code == 422
    assert "bucket+source_table" in r.text


def test_register_plain_bucket_without_catalog_is_422_with_hint(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    # No data_source.databricks.catalog configured on the test instance and
    # the bucket is undotted — the route must say how to fix it.
    r = c.post(
        "/api/admin/register-table",
        json=_payload(name="dbx_nocat", source_query=None, bucket="sales", source_table="orders"),
        headers=_auth(token),
    )
    assert r.status_code == 422
    assert "catalog" in r.text


def test_register_schema_only_bucket_resolves_against_pinned_connection_catalog(seeded_app):
    """TCRD-277 Devin follow-up: a schema-only `bucket` used to resolve
    against the legacy `data_source.databricks.catalog` instance config even
    when the row was pinned to a `source_connections` row carrying its OWN
    catalog — which fails outright on an instance configured only through
    `source_connections` (no legacy `data_source.databricks.*` block at
    all, exactly this test's setup). The connection's own `config.catalog`
    must be what a pinned row resolves against."""
    import uuid

    from src.repositories import source_connections_repo

    conn_id = f"dbx-conn-{uuid.uuid4().hex[:8]}"
    source_connections_repo().create(
        id=conn_id,
        name="Pinned Databricks",
        source_type="databricks",
        config={"host": "https://example.databricks.com", "warehouse_id": "wh1", "catalog": "main"},
    )
    try:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        r = c.post(
            "/api/admin/register-table",
            json=_payload(
                name="dbx_pinned_cat",
                source_query=None,
                bucket="sales",
                source_table="orders",
                connection_id=conn_id,
            ),
            headers=_auth(token),
        )
        assert r.status_code in (200, 201), r.text
        listed = c.get("/api/admin/registry", headers=_auth(token)).json()
        row = next(t for t in listed["tables"] if t["name"] == "dbx_pinned_cat")
        assert row["source_query"] == "SELECT * FROM `main`.`sales`.`orders`"
    finally:
        source_connections_repo().delete(conn_id)


def test_register_pinned_connection_without_catalog_is_422_naming_the_connection(seeded_app):
    """A pinned connection with no `config.catalog` of its own must not
    silently fall through to the legacy instance config (which, on this
    test instance, has none either) — the 422 must point at the
    connection, not at instance.yaml."""
    import uuid

    from src.repositories import source_connections_repo

    conn_id = f"dbx-conn-{uuid.uuid4().hex[:8]}"
    source_connections_repo().create(
        id=conn_id,
        name="Pinned Databricks No Catalog",
        source_type="databricks",
        config={"host": "https://example.databricks.com", "warehouse_id": "wh1"},
    )
    try:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        r = c.post(
            "/api/admin/register-table",
            json=_payload(
                name="dbx_pinned_nocat",
                source_query=None,
                bucket="sales",
                source_table="orders",
                connection_id=conn_id,
            ),
            headers=_auth(token),
        )
        assert r.status_code == 422, r.text
        assert conn_id in r.text
    finally:
        source_connections_repo().delete(conn_id)


def test_update_cannot_flip_databricks_row_out_of_materialized(seeded_app):
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post("/api/admin/register-table", json=_payload(name="dbx_upd"), headers=_auth(token))
    assert r.status_code in (200, 201), r.text
    row_id = r.json().get("id") or "dbx_upd"

    r = c.put(
        f"/api/admin/registry/{row_id}",
        json={"query_mode": "local"},
        headers=_auth(token),
    )
    assert r.status_code == 422, r.text
    assert "materialized" in r.text


def test_register_rejects_connection_id_of_a_different_source_type(seeded_app):
    """Devin round-2 finding: a `connection_id` that exists but belongs to a
    keboola connection must not silently resolve through
    `_databricks_default_catalog` (which would read an unrelated
    connection's `config.catalog`) — the FK check has to also check
    `source_type` coherence, not just existence."""
    import uuid

    from src.repositories import source_connections_repo

    conn_id = f"kbc-conn-{uuid.uuid4().hex[:8]}"
    source_connections_repo().create(
        id=conn_id,
        name="A Keboola connection",
        source_type="keboola",
        config={"stack_url": "https://connection.keboola.com"},
        token_env="KEBOOLA_STORAGE_TOKEN",
    )
    try:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        r = c.post(
            "/api/admin/register-table",
            json=_payload(name="dbx_wrong_conn_type", connection_id=conn_id),
            headers=_auth(token),
        )
        assert r.status_code == 400, r.text
        assert conn_id in r.text
        assert "keboola" in r.text
    finally:
        source_connections_repo().delete(conn_id)


def test_update_rejects_connection_id_of_a_different_source_type(seeded_app):
    """Same coherence check on the PUT re-pin path."""
    import uuid

    from src.repositories import source_connections_repo

    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post("/api/admin/register-table", json=_payload(name="dbx_repin"), headers=_auth(token))
    assert r.status_code in (200, 201), r.text

    conn_id = f"kbc-conn-{uuid.uuid4().hex[:8]}"
    source_connections_repo().create(
        id=conn_id,
        name="A Keboola connection",
        source_type="keboola",
        config={"stack_url": "https://connection.keboola.com"},
        token_env="KEBOOLA_STORAGE_TOKEN",
    )
    try:
        r = c.put(
            "/api/admin/registry/dbx_repin",
            json={"connection_id": conn_id},
            headers=_auth(token),
        )
        assert r.status_code == 400, r.text
        assert conn_id in r.text
        assert "keboola" in r.text
    finally:
        source_connections_repo().delete(conn_id)


def test_register_schema_only_bucket_with_unknown_connection_id_reports_connection_400(seeded_app):
    """Devin round-2 finding: with a schema-only `bucket` AND an unknown
    `connection_id`, the connection FK/coherence check must win over the
    later catalog-resolution 422 — otherwise the admin sees "no catalog to
    resolve against" instead of the actionable "connection_id not found"."""
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/admin/register-table",
        json=_payload(
            name="dbx_badconn_schema_only",
            source_query=None,
            bucket="sales",
            source_table="orders",
            connection_id="does-not-exist",
        ),
        headers=_auth(token),
    )
    assert r.status_code == 400, r.text
    assert "does-not-exist" in r.text


def _make_conn(source_type, *, is_default=False, **config):
    import uuid

    from src.repositories import source_connections_repo

    conn_id = f"{source_type[:3]}-conn-{uuid.uuid4().hex[:8]}"
    source_connections_repo().create(
        id=conn_id,
        name=f"{source_type} {conn_id}",
        source_type=source_type,
        config=config,
        is_default=is_default,
        **({"token_env": "KEBOOLA_STORAGE_TOKEN"} if source_type == "keboola" else {}),
    )
    return conn_id


def test_update_source_type_only_rechecks_the_retained_connection(seeded_app):
    """Devin round-3: a PUT that changes only `source_type` retained the
    existing `connection_id` but skipped the coherence check, so a row could
    end up on a source type whose pinned connection belongs to the old one.
    The check runs against the MERGED pair."""
    from src.repositories import source_connections_repo

    dbx = _make_conn("databricks", host="https://example.databricks.com", warehouse_id="wh1", catalog="main")
    kbc = _make_conn("keboola", stack_url="https://connection.keboola.com")
    try:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        r = c.post(
            "/api/admin/register-table",
            json=_payload(name="dbx_retained_conn", connection_id=dbx),
            headers=_auth(token),
        )
        assert r.status_code in (200, 201), r.text
        row_id = r.json().get("id") or "dbx_retained_conn"

        # source_type-only change: the retained databricks connection is now incompatible.
        r = c.put(f"/api/admin/registry/{row_id}", json={"source_type": "keboola"}, headers=_auth(token))
        assert r.status_code == 400, r.text
        assert dbx in r.text and "keboola" in r.text

        # Both fields at once, coherent: not refused by the coherence check.
        r = c.put(
            f"/api/admin/registry/{row_id}",
            json={"source_type": "keboola", "connection_id": kbc},
            headers=_auth(token),
        )
        assert r.status_code != 400, r.text

        # Explicit null still means "use the default connection" and passes.
        r = c.put(f"/api/admin/registry/{row_id}", json={"connection_id": None}, headers=_auth(token))
        assert r.status_code != 400, r.text
    finally:
        source_connections_repo().delete(dbx)
        source_connections_repo().delete(kbc)


def test_unpinned_schema_only_bucket_uses_the_default_connection_catalog(seeded_app, monkeypatch):
    """Devin round-3: with `connection_id` absent, the catalog came from the
    legacy `data_source.databricks.catalog` even when a DEFAULT Databricks
    connection row existed — so registration embedded another workspace's
    catalog while materialization (`resolve_databricks_settings`, row-first)
    would run against the default row. The default row's catalog wins; the
    legacy config is only the last resort."""
    from app import instance_config
    from src.repositories import source_connections_repo

    real_get_value = instance_config.get_value

    def _legacy(section, *keys, default=None):
        if (section, *keys) == ("data_source", "databricks", "catalog"):
            return "legacy_ws"
        return real_get_value(section, *keys, default=default)

    monkeypatch.setattr(instance_config, "get_value", _legacy)
    dbx = _make_conn(
        "databricks", is_default=True,
        host="https://example.databricks.com", warehouse_id="wh1", catalog="conn_cat",
    )
    try:
        c = seeded_app["client"]
        token = seeded_app["admin_token"]
        r = c.post(
            "/api/admin/register-table",
            json=_payload(name="dbx_default_cat", source_query=None, bucket="sales", source_table="orders"),
            headers=_auth(token),
        )
        assert r.status_code in (200, 201), r.text
        listed = c.get("/api/admin/registry", headers=_auth(token)).json()
        row = next(t for t in listed["tables"] if t["name"] == "dbx_default_cat")
        assert row["source_query"] == "SELECT * FROM `conn_cat`.`sales`.`orders`", row["source_query"]
    finally:
        source_connections_repo().delete(dbx)


def test_unpinned_schema_only_bucket_falls_back_to_legacy_catalog_without_any_connection(seeded_app, monkeypatch):
    from app import instance_config

    real_get_value = instance_config.get_value

    def _legacy(section, *keys, default=None):
        if (section, *keys) == ("data_source", "databricks", "catalog"):
            return "legacy_ws"
        return real_get_value(section, *keys, default=default)

    monkeypatch.setattr(instance_config, "get_value", _legacy)
    c = seeded_app["client"]
    token = seeded_app["admin_token"]
    r = c.post(
        "/api/admin/register-table",
        json=_payload(name="dbx_legacy_cat", source_query=None, bucket="sales", source_table="orders"),
        headers=_auth(token),
    )
    assert r.status_code in (200, 201), r.text
    listed = c.get("/api/admin/registry", headers=_auth(token)).json()
    row = next(t for t in listed["tables"] if t["name"] == "dbx_legacy_cat")
    assert row["source_query"] == "SELECT * FROM `legacy_ws`.`sales`.`orders`", row["source_query"]


class TestTheUnpinnedCatalogErrorNamesTheRightLever:
    """`registered` counts ANY connection of the type; an unpinned row
    resolves its catalog from the DEFAULT one. An instance holding Databricks
    connections with none marked default therefore answers `registered` and
    then 422s — and the error used to send that operator to instance.yaml,
    which is not where their catalog is."""

    def _register(self, seeded_app, **overrides):
        payload = {
            "name": "unpinned_dbx",
            "source_type": "databricks",
            "bucket": "sales",  # schema only — needs a catalog from somewhere
            "source_table": "orders",
            "query_mode": "materialized",
        }
        payload.update(overrides)
        return seeded_app["client"].post(
            "/api/admin/register-table",
            json=payload,
            headers={"Authorization": f"Bearer {seeded_app['admin_token']}"},
        )

    def _connection(self, **overrides):
        from src.repositories import source_connections_repo

        payload = {
            "id": "dbx-not-default",
            "name": "warehouse-eu",
            "source_type": "databricks",
            "config": {"host": "https://dbc.example.com", "warehouse_id": "w1"},
            "token_env": "DATABRICKS_TOKEN",
            "is_default": False,
        }
        payload.update(overrides)
        source_connections_repo().create(**payload)

    def test_a_non_default_connection_that_carries_a_catalog_is_the_one_to_promote(self, seeded_app):
        self._connection(config={"host": "https://dbc.example.com", "warehouse_id": "w1", "catalog": "main"})
        r = self._register(seeded_app)
        assert r.status_code == 422, r.text
        detail = r.json()["detail"]
        assert "carries a catalog as the default" in detail, detail
        assert "'warehouse-eu'" in detail, detail
        assert "instance.yaml" not in detail, "the catalog is on a connection row, not in the config file"

    def test_when_no_connection_carries_a_catalog_the_remedy_says_to_set_one(self, seeded_app):
        """Promoting a connection that has no catalog resolves nothing, so
        "pick a default" alone would send the admin back to the same 422."""
        self._connection()  # host + warehouse_id, no catalog
        r = self._register(seeded_app, name="unpinned_dbx_nocat")
        assert r.status_code == 422, r.text
        detail = r.json()["detail"]
        assert "set a catalog on a registered Databricks connection" in detail, detail
        assert "'warehouse-eu'" in detail, detail
        assert "mark that one the default" in detail, detail

    def test_with_no_connection_at_all_the_legacy_config_is_still_the_advice(self, seeded_app):
        r = self._register(seeded_app, name="unpinned_dbx_noconn")
        assert r.status_code == 422, r.text
        assert "data_source.databricks.catalog" in r.json()["detail"]

    def test_a_malformed_catalog_on_one_connection_does_not_hide_a_usable_one(self, seeded_app):
        """Connection configs take arbitrary JSON. A non-string `catalog` used
        to raise inside the remedy helper, and the catch-all discarded every
        registered-connection remedy — so the admin was sent to instance.yaml
        while a perfectly usable connection sat right next to the broken one."""
        self._connection(id="dbx-broken", name="broken", config={"host": "h", "catalog": 7})
        self._connection(id="dbx-ok", name="warehouse-eu", config={"host": "h", "catalog": "main"})
        r = self._register(seeded_app, name="unpinned_dbx_mixed")
        assert r.status_code == 422, r.text
        detail = r.json()["detail"]
        assert "'warehouse-eu'" in detail, detail
        assert "instance.yaml" not in detail, detail

    def test_a_malformed_catalog_is_never_offered_as_the_one_to_promote(self, seeded_app):
        """The other half of the same rule: promoting a connection whose
        catalog is an object would produce SQL that cannot pass identifier
        validation, so it is not a candidate either. With no usable catalog
        anywhere, the remedy is to set one."""
        self._connection(id="dbx-obj", name="broken-obj", config={"host": "h", "catalog": {"name": "main"}})
        r = self._register(seeded_app, name="unpinned_dbx_obj")
        assert r.status_code == 422, r.text
        detail = r.json()["detail"]
        assert "set a catalog on a registered Databricks connection" in detail, detail
        assert "carries a catalog as the default" not in detail, detail
