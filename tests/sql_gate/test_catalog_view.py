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


def test_file_like_names():
    for name in ("x.parquet", "data/x.csv", "s3://b/k", "*.json", "f.csv.gz"):
        assert _r("", "", name).place == "file", name


def test_system_prefixed_names():
    for name in ("duckdb_tables", "sqlite_master", "pragma_table_info"):
        assert _r("", "", name).place == "system", name
