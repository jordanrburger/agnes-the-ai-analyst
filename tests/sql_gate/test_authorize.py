import pytest

from src.sql_gate import GatePrincipal, Refusal, check_sql, refusal_to_http
from src.sql_gate.authorization import (
    _FUNCTION_MESSAGE,
    _FUNCTION_NOT_IN_DUCKDB_MESSAGE,
    _FUNCTION_UNKNOWN_LOCALLY_MESSAGE,
)
from src.sql_gate.catalog_view import CatalogView
from src.sql_gate.parse import ParsedSql

VIEW = CatalogView(
    default_catalog="server",
    default_schemas=frozenset({"main"}),
    relations=frozenset({("server", "main", n) for n in ("orders", "secret", "agnes_sessions", "passthrough_t")} | {("server", "other", "agnes_sessions")}),
    catalogs={"server": "default", "jira": "extract", "sf": "remote", "dbx": "remote", "system": "system"},
    temp_names=frozenset({"_agnes_local_views"}),
)


def _principal(*, admin=False, views=("orders", "passthrough_t"), internal=(), paths=None, not_ready=None):
    paths = paths or {}

    def source(catalog, schema, name):
        return paths.get((catalog, schema, name), Refusal("sf_path_access_denied", 403, "denied"))

    return GatePrincipal(
        is_admin=admin,
        readable_views=frozenset(views),
        internal_readable=lambda name: name in internal,
        source_path_refusal=source,
        not_ready_message=not_ready,
    )


def _check(sql, **kwargs):
    return check_sql(sql, view=VIEW, principal=_principal(**kwargs))


def test_granted_view_passes():
    assert isinstance(_check("SELECT * FROM orders"), ParsedSql)


@pytest.mark.parametrize("sql", ['SELECT * FROM "Orders"', "SELECT * FROM MAIN.orders", "SELECT * FROM server.main.ORDERS"])
def test_case_and_quoting_pass_for_granted(sql):
    assert isinstance(_check(sql), ParsedSql)


@pytest.mark.parametrize("sql", ['SELECT * FROM "Secret"', "SELECT * FROM MAIN.secret", "SELECT * FROM server.main.SECRET"])
def test_case_and_quoting_refused_for_ungranted(sql):
    refusal = _check(sql)
    assert isinstance(refusal, Refusal) and refusal.code == "sql_reference_not_allowed" and refusal.status == 403


def test_unknown_looks_like_ungranted_for_non_admin():
    unknown = _check("SELECT * FROM does_not_exist")
    ungranted = _check("SELECT * FROM secret")
    assert unknown.code == ungranted.code == "sql_reference_not_allowed"


@pytest.mark.parametrize(
    ("sql", "admin"),
    [("SELECT * FROM does_not_exist", False), ("SELECT * FROM secret", False), ("SELECT * FROM does_not_exist", True)],
)
def test_table_being_rebuilt_is_not_ready_rather_than_denied(sql, admin):
    refusal = _check(sql, admin=admin, not_ready=lambda name: f"{name} is not ready to query yet")
    assert (refusal.code, refusal.status) == ("sql_table_not_ready", 400)
    assert refusal_to_http(refusal).detail == f"{refusal.subject} is not ready to query yet"
    assert _check(sql, admin=admin, not_ready=lambda name: None).code != "sql_table_not_ready"


def test_unknown_for_admin_is_not_found():
    refusal = _check("SELECT * FROM does_not_exist", admin=True)
    assert (refusal.code, refusal.status) == ("sql_reference_not_found", 400)


def test_admin_unknown_points_at_the_catalog():
    refusal = _check("SELECT * FROM does_not_exist", admin=True)
    assert "does not exist" in refusal.message and "`catalog`" in refusal.message
    assert "source-system" not in refusal.message


@pytest.mark.parametrize("admin", [False, True])
def test_a_source_system_path_is_named_as_one(admin):
    refusal = _check('SELECT * FROM "in.c-MODEL_02.BI_FINANCE_REVENUE"', admin=admin)
    assert refusal.code != "sql_file_reference"
    assert "in.c-MODEL_02.BI_FINANCE_REVENUE" in refusal.message
    assert "source-system" in refusal.message and "`catalog`" in refusal.message


def test_non_admin_unknown_and_ungranted_read_the_same():
    unknown = _check("SELECT * FROM does_not_exist")
    ungranted = _check("SELECT * FROM secret")
    assert unknown.status == ungranted.status == 403
    assert unknown.message.replace("does_not_exist", "?") == ungranted.message.replace("secret", "?")


def test_admin_reads_extract_catalog():
    assert isinstance(_check("SELECT * FROM jira.main.issues", admin=True), ParsedSql)


def test_non_admin_extract_catalog_refused():
    refusal = _check("SELECT * FROM jira.main.issues")
    assert refusal.code == "sql_reference_not_allowed" and "un-granted source catalog" in refusal.message


def test_granted_passthrough_by_name_passes():
    assert isinstance(_check("SELECT * FROM passthrough_t"), ParsedSql)


def test_source_path_uses_engine_decision():
    ok = _check("SELECT * FROM sf.s.t", paths={("sf", "s", "t"): None})
    assert isinstance(ok, ParsedSql)
    refused = _check("SELECT * FROM sf.s.t")
    assert refused.code == "sf_path_access_denied"


def test_internal_table_uses_internal_check():
    assert isinstance(_check("SELECT * FROM agnes_sessions", internal=("agnes_sessions",)), ParsedSql)
    assert _check("SELECT * FROM agnes_sessions").code == "sql_reference_not_allowed"


@pytest.mark.parametrize("admin", [False, True])
@pytest.mark.parametrize("sql", ["SELECT * FROM information_schema.tables", "SELECT * FROM duckdb_tables", "SHOW TABLES", "SELECT * FROM _agnes_local_views", "SELECT * FROM system.main.duckdb_settings", "SHOW TABLES FROM jira", "SHOW TABLES FROM server", "SELECT * FROM (SHOW TABLES FROM jira)", "SELECT * FROM (SHOW ALL TABLES)"])
def test_metadata_refused_for_everyone(sql, admin):
    refusal = _check(sql, admin=admin)
    assert (refusal.code, refusal.status) == ("sql_catalog_metadata", 400)


@pytest.mark.parametrize("sql", ["SELECT * FROM (DESCRIBE orders)", "SELECT * FROM (SUMMARIZE orders)"])
def test_describe_and_summarize_of_a_granted_view_pass(sql):
    assert isinstance(_check(sql), ParsedSql)


@pytest.mark.parametrize("sql", ["SELECT * FROM (DESCRIBE secret)", "SELECT * FROM (SUMMARIZE secret)"])
def test_describe_and_summarize_of_an_ungranted_view_are_refused(sql):
    assert _check(sql).code == "sql_reference_not_allowed"


@pytest.mark.parametrize("admin", [False, True])
def test_files_refused_for_everyone(admin):
    refusal = _check("SELECT * FROM 'x.parquet'", admin=admin)
    assert (refusal.code, refusal.status) == ("sql_file_reference", 400)


@pytest.mark.parametrize("admin", [False, True])
@pytest.mark.parametrize("sql", ["SELECT * FROM read_csv('x')", "SELECT getenv('HOME')", "SELECT * FROM glob('*')", "SELECT * FROM query('select 1')"])
def test_functions_refused_for_everyone(sql, admin):
    refusal = _check(sql, admin=admin)
    assert (refusal.code, refusal.status) == ("sql_function_not_allowed", 400)


@pytest.mark.parametrize(
    "sql, name, message",
    [
        ("SELECT format_date('%Y', current_date())", "format_date", _FUNCTION_UNKNOWN_LOCALLY_MESSAGE),
        ("SELECT getenv('HOME')", "getenv", _FUNCTION_MESSAGE),
        ("SELECT format_date('%Y', current_date()) FROM orders", "format_date", _FUNCTION_NOT_IN_DUCKDB_MESSAGE),
        ("SELECT IFF(id > 0, 'a', 'b') FROM orders", "iff", _FUNCTION_NOT_IN_DUCKDB_MESSAGE),
        ("SELECT * FROM external_query('c', 'select 1')", "external_query", _FUNCTION_MESSAGE),
    ],
)
def test_function_refusal_tells_a_missing_duckdb_function_from_a_forbidden_one(sql, name, message):
    refusal = _check(sql)
    assert (refusal.code, refusal.status) == ("sql_function_not_allowed", 400)
    assert refusal.message == message.format(name=name)


def test_cte_shadowing_from_earlier_cte_is_checked():
    sql = "WITH x AS (SELECT * FROM secret), secret AS (SELECT * FROM orders) SELECT * FROM x"
    assert _check(sql).code == "sql_reference_not_allowed"


def test_internal_failure_is_a_refusal(monkeypatch):
    import src.sql_gate.authorization as authorization_module

    monkeypatch.setattr(authorization_module, "resolve", lambda ref, view: (_ for _ in ()).throw(RuntimeError("x")))
    refusal = _check("SELECT * FROM orders")
    assert isinstance(refusal, Refusal) and (refusal.code, refusal.status) == ("catalog_gate_unavailable", 503)


def test_parse_stage_failure_is_not_inspectable(monkeypatch):
    import src.sql_gate.authorization as authorization_module

    monkeypatch.setattr(authorization_module, "parse_sql", lambda sql, max_bytes: (_ for _ in ()).throw(RuntimeError("x")))
    refusal = _check("SELECT * FROM orders")
    assert isinstance(refusal, Refusal) and refusal.code == "sql_not_inspectable"


def test_max_bytes_lookup_failure_is_a_refusal(monkeypatch):
    import src.sql_length as sql_length

    monkeypatch.setattr(sql_length, "max_inspected_sql_bytes", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert _check("SELECT * FROM orders").code == "sql_not_inspectable"


@pytest.mark.parametrize("sql", ["SELECT * FROM other.agnes_sessions", "SELECT * FROM server.other.agnes_sessions"])
def test_internal_name_in_other_schema_refused(sql):
    refusal = _check(sql, internal=("agnes_sessions",))
    assert refusal.code == "sql_reference_not_allowed"


def test_refusal_to_http_keeps_string_detail_for_stack_message():
    exc = refusal_to_http(_check("SELECT * FROM secret"))
    assert exc.status_code == 403 and isinstance(exc.detail, str)


def test_refusal_to_http_new_codes_are_dicts():
    exc = refusal_to_http(_check("SELECT getenv('x')"))
    assert exc.detail == {"error": "sql_function_not_allowed", "message": exc.detail["message"], "function": "getenv"}


def test_refusal_to_http_catalog_unavailable():
    from src.sql_gate import catalog_unavailable_refusal

    exc = refusal_to_http(catalog_unavailable_refusal())
    assert exc.status_code == 503
    assert exc.detail == {
        "reason": "catalog_gate_unavailable",
        "hint": "Agnes could not verify which data sources this query may reference; retry the query.",
    }


def test_refusal_to_http_engine_path_uses_subject_detail():
    refusal = Refusal("sf_path_access_denied", 403, "denied", subject_detail={"error": "sf_path_access_denied"})
    exc = refusal_to_http(refusal)
    assert exc.status_code == 403 and exc.detail == {"error": "sf_path_access_denied"}


@pytest.mark.parametrize(
    "sql",
    [
        'SELECT * FROM somesrc.main."_remote_attach"',
        "SELECT url FROM x.main._remote_attach",
        'SELECT * FROM jira.main."_meta"',
        "SELECT * FROM _remote_links",
        "SELECT * FROM sf.s._meta",
    ],
)
def test_internal_extract_tables_refused_for_non_admin_anywhere(sql):
    from src.sql_gate.authorization import INTERNAL_EXTRACT_TABLE_MESSAGE

    refusal = _check(sql)
    assert (refusal.code, refusal.status, refusal.message) == (
        "sql_reference_not_allowed",
        403,
        INTERNAL_EXTRACT_TABLE_MESSAGE,
    )
    http = refusal_to_http(refusal)
    assert (http.status_code, http.detail) == (403, INTERNAL_EXTRACT_TABLE_MESSAGE)


def test_internal_extract_tables_follow_placement_for_admin():
    assert _check("SELECT * FROM jira.main._meta", admin=True).__class__ is ParsedSql


def test_unattached_engine_alias_goes_to_the_engine_decision():
    view = CatalogView(
        default_catalog="server",
        default_schemas=frozenset({"main"}),
        relations=frozenset(),
        catalogs={"server": "default"},
        temp_names=frozenset(),
    )
    seen = []

    def source(catalog, schema, name):
        seen.append((catalog, schema, name))
        return Refusal("kbc_path_not_registered", 403, "nope", subject_detail={"reason": "kbc_path_not_registered"})

    principal = GatePrincipal(
        is_admin=True,
        readable_views=frozenset(),
        internal_readable=lambda name: False,
        source_path_refusal=source,
    )
    refusal = check_sql('SELECT * FROM kbc."in.c-main".orders', view=view, principal=principal)
    assert refusal.code == "kbc_path_not_registered"
    assert seen == [("kbc", "in.c-main", "orders")]
    assert refusal_to_http(refusal).detail == {"reason": "kbc_path_not_registered"}


def test_an_input_resolves_only_as_a_bare_name_and_never_shadows_a_relation():
    from dataclasses import replace

    with_input = replace(VIEW, input_names=frozenset({"crm_mrr"}))
    principal = _principal()
    joined = check_sql(
        "SELECT * FROM orders o JOIN crm_mrr c ON c.month = o.month", view=with_input, principal=principal
    )
    assert isinstance(joined, ParsedSql)
    for sql in ("SELECT * FROM main.crm_mrr", "SELECT * FROM temp.main.crm_mrr", "SELECT * FROM server.main.crm_mrr"):
        assert isinstance(check_sql(sql, view=with_input, principal=principal), Refusal)
    assert check_sql("SELECT * FROM crm_mrr", view=VIEW, principal=principal).code == "sql_reference_not_allowed"
    shadowing = check_sql("SELECT 1", view=replace(VIEW, input_names=frozenset({"orders"})), principal=principal)
    assert (shadowing.code, shadowing.status, shadowing.subject) == ("input_name_collision", 422, "orders")
