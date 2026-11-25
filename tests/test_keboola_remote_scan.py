from app.keboola_remote_scan import scan_refusal

ROWS = [
    {
        "id": "big_t",
        "name": "big_t",
        "source_type": "keboola",
        "query_mode": "remote",
        "bucket": "in.c-x",
        "source_table": "big_t",
    },
    {
        "id": "small_t",
        "name": "small_t",
        "source_type": "keboola",
        "query_mode": "remote",
        "bucket": "in.c-x",
        "source_table": "small_t",
    },
]


def _count(row):
    return 900_000 if row["name"] == "big_t" else 10


def test_aggregate_on_large_remote_table_is_refused():
    detail = scan_refusal("SELECT COUNT(*) FROM big_t", ROWS, count_rows=_count)
    assert detail["reason"] == "remote_scan_too_many_rows"
    assert detail["rows"] == 900_000 and detail["limit_rows"] == 800_000


def test_small_table_plain_limit_and_unknown_count_are_not_refused():
    assert scan_refusal("SELECT COUNT(*) FROM small_t", ROWS, count_rows=_count) is None
    assert scan_refusal("SELECT * FROM big_t LIMIT 5", ROWS, count_rows=_count) is None
    assert scan_refusal("SELECT COUNT(*) FROM big_t", ROWS, count_rows=lambda r: None) is None


def test_limit_with_filter_is_still_refused():
    assert scan_refusal("SELECT * FROM big_t WHERE a = 1 LIMIT 5", ROWS, count_rows=_count) is not None


def test_cte_shadow_and_main_qualified_view_are_refused():
    shadow = "WITH big_t AS (SELECT * FROM big_t WHERE a = 1) SELECT COUNT(*) FROM big_t"
    assert scan_refusal(shadow, ROWS, count_rows=_count) is not None
    assert scan_refusal("SELECT COUNT(*) FROM main.big_t", ROWS, count_rows=_count) is not None
    assert scan_refusal("SELECT COUNT(*) FROM analytics.main.big_t", ROWS, count_rows=_count) is not None
    assert scan_refusal("SELECT COUNT(*) FROM analytics.big_t", ROWS, count_rows=_count) is not None


def test_tables_the_caller_cannot_access_are_neither_sized_nor_named():
    assert scan_refusal("SELECT COUNT(*) FROM big_t", ROWS, ["small_t"], count_rows=_count) is None
    detail = scan_refusal("SELECT COUNT(*) FROM big_t", ROWS, ["big_t"], count_rows=_count)
    assert detail["tables"] == ["big_t"]


def test_global_alias_path_does_not_match_a_named_connection_row():
    named = [{**ROWS[0], "connection_id": "c2"}]
    assert scan_refusal('SELECT COUNT(*) FROM kbc."in.c-x".big_t', named, count_rows=_count) is None
    assert scan_refusal('SELECT COUNT(*) FROM kbc_c2."in.c-x".big_t', named, count_rows=_count) is not None
