import pytest

from src.sql_gate.catalog_view import CatalogView, resolve
from src.sql_gate.parse import RelationRef

VIEW = CatalogView(
    default_catalog="server",
    default_schemas=frozenset({"main", "information_schema", "pg_catalog"}),
    relations=frozenset({("server", "main", "orders"), ("server", "main", "items"), ("jira", "main", "issues")}),
    catalogs={
        "server": "default",
        "jira": "extract",
        "bq": "remote",
        "sf": "remote",
        "system": "system",
        "temp": "system",
    },
    temp_names=frozenset({"_agnes_local_views"}),
)


def _r(catalog, schema, name):
    return resolve(RelationRef(catalog, schema, name, ".".join(p for p in (catalog, schema, name) if p)), VIEW)


def test_unqualified_default():
    r = _r("", "", "orders")
    assert (r.place, r.catalog, r.schema, r.name) == ("default", "server", "main", "orders")


def test_unqualified_unknown():
    assert _r("", "", "nope").place == "unknown"


def test_unqualified_temp_name_is_system():
    assert _r("", "", "_agnes_local_views").place == "system"


def test_two_part_schema_first():
    assert _r("", "main", "orders").place == "default"
    assert _r("", "information_schema", "tables").place == "system"


def test_two_part_catalog_when_not_a_schema():
    r = _r("", "jira", "issues")
    assert (r.place, r.catalog, r.schema) == ("extract", "jira", "main")


def test_two_part_name_that_is_both_a_schema_and_a_catalog_is_unknown():
    view = CatalogView(
        default_catalog="server",
        default_schemas=frozenset({"main", "jira"}),
        relations=frozenset({("server", "jira", "issues"), ("jira", "main", "issues")}),
        catalogs={"server": "default", "jira": "extract"},
        temp_names=frozenset(),
    )
    for name in ("issues", "absent"):
        r = resolve(RelationRef("", "jira", name, f"jira.{name}"), view)
        assert r.place == "unknown", name


def test_three_part():
    assert _r("jira", "main", "issues").place == "extract"
    assert _r("bq", "ds", "t").place == "remote"
    assert _r("system", "main", "duckdb_tables").place == "system"
    assert _r("nope", "main", "t").place == "unknown"


def test_default_catalog_named_explicitly():
    assert _r("server", "main", "orders").place == "default"


@pytest.mark.parametrize(
    "name",
    [
        "x.parquet",
        "data/x.csv",
        "data\\x",
        "s3://b/k",
        "https://example.com/data",
        "*.json",
        "part-?",
        "part[12]",
        "f.csv.gz",
        "f.tsv",
        "f.ndjson",
        "f.jsonl.zst",
        "f.txt",
        "f.xlsx",
        "f.arrow",
        "f.avro",
        "f.duckdb",
        "f.db",
        "f.ddb",
        "f.sqlite",
        "f.sqlite3",
        "f.parq",
        "F.DUCKDB",
        "f.db.gz",
        "X.PARQUET",
    ],
)
def test_file_like_names(name):
    assert _r("", "", name).place == "file", name


@pytest.mark.parametrize(
    "name",
    ["in.c-model_02.bi_finance_revenue", "a.b", "orders.v2", "x.parquet_backup", "report.csv.old", "ns:name"],
)
def test_a_dotted_identifier_is_resolved_as_a_name_not_a_file(name):
    assert _r("", "", name).place == "unknown", name


def test_system_prefixed_names():
    for name in ("duckdb_tables", "sqlite_master", "pragma_table_info"):
        assert _r("", "", name).place == "system", name


def test_catalog_classification():
    from src.sql_gate.catalog_view import classify_catalog

    cases = {
        ("server", "duckdb", False): "default",
        ("system", "duckdb", True): "system",
        ("temp", "duckdb", True): "system",
        ("memory", "duckdb", False): "system",
        ("__ducklake_metadata_lake", "duckdb", False): "system",
        ("jira", "duckdb", False): "extract",
        ("bq", "bigquery", False): "remote",
        ("kbc", "keboola", False): "remote",
        ("sf", "snowflake", False): "remote",
        ("uc", "uc_catalog", False): "remote",
        ("pg", "postgres", False): "unknown",
        ("odd", "sqlite", False): "unknown",
    }
    for (name, engine_type, internal), expected in cases.items():
        assert classify_catalog(name, engine_type, internal, "server") == expected, name


def test_remote_engine_set_covers_every_extension_the_connectors_attach():
    from connectors.databricks.attach import UC_EXTENSION
    from connectors.snowflake.attach import SF_EXTENSION
    from src.sql_gate.catalog_view import REMOTE_ENGINE_TYPES

    assert {"bigquery", "keboola", SF_EXTENSION, UC_EXTENSION} <= REMOTE_ENGINE_TYPES


def test_unknown_catalog_kind_resolves_unknown():
    view = CatalogView(
        default_catalog="server",
        default_schemas=frozenset({"main"}),
        relations=frozenset(),
        catalogs={"server": "default", "pg": "unknown"},
        temp_names=frozenset(),
    )
    assert resolve(RelationRef("pg", "public", "t", "pg.public.t"), view).place == "unknown"
    assert resolve(RelationRef("", "pg", "t", "pg.t"), view).place == "unknown"


class _RecordingConnection:
    def __init__(self, conn):
        self._conn = conn
        self.statements: list[str] = []

    def execute(self, sql, *args, **kwargs):
        self.statements.append(sql)
        return self._conn.execute(sql, *args, **kwargs)


def test_from_connection_refuses_without_a_snapshot_and_never_lists_live(tmp_path):
    import duckdb
    import pytest

    from src.sql_gate.catalog_view import CatalogSnapshotUnavailable

    conn = duckdb.connect()
    extract = tmp_path / "jira.duckdb"
    duckdb.connect(str(extract)).close()
    conn.execute(f"ATTACH '{extract}' AS jira (READ_ONLY)")
    recorded = _RecordingConnection(conn)
    with pytest.raises(CatalogSnapshotUnavailable):
        CatalogView.from_connection(recorded, extra_default_names=[])
    listing = ("information_schema", "duckdb_tables", "duckdb_views", "duckdb_schemas", "show ")
    assert not [sql for sql in recorded.statements if any(word in sql.lower() for word in listing)]


def test_from_connection_refuses_a_snapshot_of_the_wrong_shape():
    import duckdb
    import pytest

    from src.sql_gate.catalog_view import CatalogSnapshotUnavailable

    conn = duckdb.connect()
    conn.execute("CREATE TEMP TABLE _agnes_local_views AS SELECT 'x' AS table_name")
    with pytest.raises(CatalogSnapshotUnavailable):
        CatalogView.from_connection(conn, extra_default_names=[])


def test_from_connection_reads_the_snapshot_and_classifies_catalogs(tmp_path):
    import duckdb

    from src.db import snapshot_local_views

    conn = duckdb.connect(str(tmp_path / "server.duckdb"))
    conn.execute("CREATE TABLE orders(a INT)")
    extract = tmp_path / "jira.duckdb"
    duckdb.connect(str(extract)).close()
    conn.execute(f"ATTACH '{extract}' AS jira (READ_ONLY)")
    snapshot_local_views(conn)
    view = CatalogView.from_connection(conn, extra_default_names=["registered_t"])
    assert view.default_catalog == "server"
    assert view.catalogs["server"] == "default"
    assert view.catalogs["jira"] == "extract"
    assert view.catalogs["system"] == "system"
    assert {("server", "main", "orders"), ("server", "main", "registered_t")} <= view.relations


def test_extra_name_that_duckdb_binds_to_a_builtin_is_not_a_default_relation():
    import duckdb

    from src.db import snapshot_local_views

    conn = duckdb.connect()
    snapshot_local_views(conn)
    view = CatalogView.from_connection(conn, extra_default_names=["pg_tables", "pg_settings", "registered_t"])
    for name in ("pg_tables", "pg_settings"):
        assert resolve(RelationRef("", "", name, name), view).place in {"system", "unknown"}, name
    assert resolve(RelationRef("", "", "registered_t", "registered_t"), view).place == "default"


@pytest.mark.parametrize("alias", ["bq", "sf", "kbc", "dbx"])
def test_engine_alias_is_remote_even_when_not_attached(alias):
    view = CatalogView(
        default_catalog="server",
        default_schemas=frozenset({"main"}),
        relations=frozenset(),
        catalogs={"server": "default"},
        temp_names=frozenset(),
    )
    three = resolve(RelationRef(alias, "ds", "tbl", f"{alias}.ds.tbl"), view)
    assert (three.place, three.catalog, three.schema, three.name) == ("remote", alias, "ds", "tbl")
    two = resolve(RelationRef("", alias, "tbl", f"{alias}.tbl"), view)
    assert (two.place, two.catalog) == ("remote", alias)


@pytest.mark.parametrize("kind", ["extract", "system", "default"])
def test_engine_alias_is_remote_whatever_the_attached_catalog_says(kind):
    view = CatalogView(
        default_catalog="server",
        default_schemas=frozenset({"main"}),
        relations=frozenset(),
        catalogs={"server": "default", "kbc": kind},
        temp_names=frozenset(),
    )
    assert resolve(RelationRef("kbc", "in.c-main", "orders", "kbc.in.c-main.orders"), view).place == "remote"


def test_an_unattached_catalog_that_is_not_an_engine_alias_stays_unknown():
    view = CatalogView(
        default_catalog="server",
        default_schemas=frozenset({"main"}),
        relations=frozenset(),
        catalogs={"server": "default"},
        temp_names=frozenset(),
    )
    assert resolve(RelationRef("main", "sales", "orders", "main.sales.orders"), view).place == "unknown"
