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
    assert detail["rows"] == 900_000 and detail["limit_rows"] == 500_000


def test_small_table_plain_limit_and_unknown_count_are_not_refused():
    assert scan_refusal("SELECT COUNT(*) FROM small_t", ROWS, count_rows=_count) is None
    assert scan_refusal("SELECT * FROM big_t LIMIT 5", ROWS, count_rows=_count) is None
    assert scan_refusal("SELECT COUNT(*) FROM big_t", ROWS, count_rows=lambda r: None) is None


def test_limit_with_filter_is_still_refused():
    assert scan_refusal("SELECT * FROM big_t WHERE a = 1 LIMIT 5", ROWS, count_rows=_count) is not None
