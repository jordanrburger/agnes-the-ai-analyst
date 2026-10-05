"""The /api/query guard scanner must split SQL into code, literals and comments
exactly where DuckDB does. Where it opens a literal DuckDB does not open (an
identifier ending in ``$$``), or keeps a comment open past where DuckDB ends
it, the access checks read a different statement than the one DuckDB runs."""

from __future__ import annotations

import random

import duckdb
import pytest

from app.api.query import _scan_and_mask_sql, _UnterminatedSqlLiteralError

SECRET = "SERVICE-SECRET"

HIDDEN_REFERENCE_PAYLOADS = [
    "SELECT 'a\\' AS z, 1 AS x$$, * FROM bq.fin/**/.ue_src -- $$ ''",
    "SELECT 1 AS x$$, * FROM bq.fin/**/.ue_src -- $$",
    "SELECT 1 AS x$tag$, * FROM bq.fin/**/.ue_src -- $tag$",
    "SELECT 1 AS x$1$$, * FROM bq.fin/**/.ue_src -- $$",
    "SELECT 1 AS é$$, * FROM bq.fin/**/.ue_src -- $$",
    "SELECT 1 AS €$$, * FROM bq.fin/**/.ue_src -- $$",
    "SELECT 1_$$, * FROM bq.fin/**/.ue_src -- $$",
    "SELECT 1e$$, * FROM bq.fin/**/.ue_src -- $$",
    "SELECT 1 /* $$ */ AS y　$$, * FROM bq.fin/**/.ue_src -- $$",
    "SELECT E'\\'' AS y　$$, * FROM bq.fin/**/.ue_src -- $$",
    "SELECT 1 AS z -- '\r, * FROM bq.fin/**/.ue_src -- '",
    "SELECT 1 AS z -- $$\r, * FROM bq.fin/**/.ue_src -- $$",
]


def _bq_file(tmp_path) -> str:
    path = tmp_path / "bq.duckdb"
    if not path.exists():
        conn = duckdb.connect(str(path))
        conn.execute(f"CREATE SCHEMA fin; CREATE TABLE fin.ue_src AS SELECT '{SECRET}' AS secret, 1 AS x")
        conn.close()
    return str(path)


@pytest.fixture
def ungranted_bq_table(seeded_app, monkeypatch, tmp_path):
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    sys_conn = get_system_db()
    try:
        TableRegistryRepository(sys_conn).register(
            id="bq.fin.ue_src",
            name="ue_src",
            source_type="bigquery",
            bucket="fin",
            source_table="ue_src",
            query_mode="remote",
        )
    finally:
        sys_conn.close()
    path = _bq_file(tmp_path)

    def _reader():
        conn = duckdb.connect(":memory:")
        conn.execute(f"ATTACH '{path}' AS bq (READ_ONLY)")
        return conn

    monkeypatch.setattr("app.api.query.get_analytics_db_readonly", _reader)
    monkeypatch.setattr("app.api.query._bq_dry_run_bytes", lambda *a, **k: 1024, raising=False)
    return seeded_app


def _post(app, sql: str):
    return app["client"].post(
        "/api/query",
        json={"sql": sql},
        headers={"Authorization": f"Bearer {app['analyst_token']}"},
    )


def test_plain_reference_is_refused_for_an_analyst_without_a_grant(ungranted_bq_table):
    r = _post(ungranted_bq_table, "SELECT * FROM bq.fin.ue_src")
    assert r.status_code in (400, 403), r.text
    assert SECRET not in r.text


@pytest.mark.parametrize("sql", HIDDEN_REFERENCE_PAYLOADS)
def test_payload_reaches_duckdb_as_a_table_read(sql, tmp_path):
    conn = duckdb.connect(":memory:")
    conn.execute(f"ATTACH '{_bq_file(tmp_path)}' AS bq (READ_ONLY)")
    assert SECRET in str(conn.execute(sql).fetchall())


@pytest.mark.parametrize("sql", HIDDEN_REFERENCE_PAYLOADS)
def test_hidden_reference_is_refused_for_an_analyst_without_a_grant(ungranted_bq_table, sql):
    r = _post(ungranted_bq_table, sql)
    assert r.status_code in (400, 403), r.text
    assert SECRET not in r.text


def _masked(sql: str) -> str:
    return _scan_and_mask_sql(sql, mask_comments=True, strict=False)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1 AS x$$, 2 AS visible -- $$",
        "SELECT 1 AS x$tag$, 2 AS visible -- $tag$",
        "SELECT 1 AS _$$, 2 AS visible -- $$",
        "SELECT 1 AS Ex$$, 2 AS visible -- $$",
        "SELECT 0x1$$, 2 AS visible -- $$",
        "SELECT 1 AS x$$a, 2 AS visible -- $$",
        "SELECT ?1e5$$, 2 AS visible -- $$",
        "SELECT 1 AS z -- c\r, 2 AS visible",
        "SELECT 1 AS x$$, 2 AS y　$$, 3 AS visible -- $$",
        "SELECT 1 /* $$ */ AS y　$$, 3 AS visible -- $$",
    ],
)
def test_text_duckdb_reads_as_code_stays_visible(sql):
    assert "visible" in _masked(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT $$hidden$$",
        "SELECT $tag$hidden$tag$",
        "SELECT $1$$hidden$$",
        "SELECT 1_0$$hidden$$",
        "SELECT 1e5$$hidden$$",
        "SELECT 1.$$hidden$$",
        "SELECT x.$$hidden$$",
        'SELECT "x"$$hidden$$',
        "SELECT 'a'$$hidden$$",
        "SELECT $$a$$$$hidden$$",
        "SELECT $é$hidden$é$",
        "SELECT $€$hidden$€$",
        "SELECT $　$hidden$　$",
        "SELECT 1 AS y　$$hidden$$",
        "SELECT 1E'hidden'",
        "SELECT 1..1.E1e'hidden'",
    ],
)
def test_text_duckdb_reads_as_a_literal_is_masked(sql):
    assert "hidden" not in _masked(sql)


_FRAGMENTS = [
    *("x", "E", "e", "b", "_", "1", "0", "5", "1_0", ".", "..", "1.", "1e", "e-", "0x", "AS"),
    *("$", "$$", "$a$", "$\u00e9$", "$1", "$b", "a$", "?", "?1"),
    *("'", "''", "E'", "N'", "U&", "\\", '"', "\u00e9"),
    *("--", "/*", "*/", "\n", "\r", "\t", " "),
    *(",", "+", "*", "/", "-", "::", "~", "!", "@", "|", "%", "^", "&", "<", ">", "=", "(", ")", ";", ":"),
]


def _char_index(sql: str, byte_offset: int) -> int:
    return len(sql.encode()[:byte_offset].decode())


def test_literal_boundaries_agree_with_duckdb_tokenizer():
    rng = random.Random(1729)
    checked = 0
    for _ in range(4000):
        sql = "SELECT " + "".join(rng.choice(_FRAGMENTS) for _ in range(rng.randint(1, 14)))
        try:
            masked = _scan_and_mask_sql(sql, mask_comments=True, strict=True)
            literals_only = _scan_and_mask_sql(sql, mask_comments=False, strict=True)
        except _UnterminatedSqlLiteralError:
            continue
        for offset, kind in duckdb.tokenize(sql):
            index = _char_index(sql, offset)
            if kind == duckdb.token_type.string_const:
                while sql[index] in "bBxXnNuU&":
                    index += 1
                assert literals_only[index] == " ", (sql, index)
            else:
                assert masked[index] != " ", (sql, index)
        checked += 1
    assert checked > 1000


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1 AS x$$, * FROM users -- $$",
        "SELECT 1 AS x$tag$, * FROM users -- $tag$",
        "SELECT 1_$$, * FROM users -- $$",
        "SELECT 1 AS z -- '$$'\n, x$$, * FROM users -- $$",
    ],
)
def test_internal_denylist_sees_a_reference_after_an_identifier_ending_in_dollars(sql):
    from connectors.internal.access import _sensitive_table_reference, _strip_sql_noise

    assert _sensitive_table_reference(_strip_sql_noise(sql), ["users"]) == "users"


def test_internal_routing_sees_an_alias_after_an_identifier_ending_in_dollars():
    from connectors.internal.access import INTERNAL_TABLES, find_internal_refs

    alias = INTERNAL_TABLES[0].registry_id
    assert find_internal_refs(f"SELECT 1 AS x$$, * FROM {alias} -- $$") == [alias]
