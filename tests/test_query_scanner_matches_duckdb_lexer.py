from __future__ import annotations

import json
import random
import uuid

import duckdb
import pytest

from app.api.query import _AmbiguousSqlQuotingError, _scan_and_mask_sql, _UnterminatedSqlLiteralError
from src.db import snapshot_local_views
from src.duckdb_sql_lexer import duckdb_sql_spans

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
    "WITH u AS (SELECT 1 `'`--') SELECT * FROM bq.fin.ue_src\n",
    "WITH u AS (SELECT 1 `'`--') SELECT * FROM bq.fin/**/.ue_src\n",
    "WITH u AS (SELECT 1 `'`') SELECT * FROM bq.fin/**/.ue_src -- '",
    "WITH u AS (SELECT 1 `E'`') SELECT * FROM bq.fin/**/.ue_src -- '",
    "WITH u AS (SELECT 1 `$$`--$$) SELECT * FROM bq.fin.ue_src\n",
    "WITH u AS (SELECT 1 `'` --'), v AS (SELECT * FROM bq.fin.ue_src) SELECT * FROM v",
    "WITH u AS (SELECT 1 `/*`--`*/) SELECT * FROM bq.fin.ue_src",
    "WITH a AS (SELECT 1 ` 2), b AS (SELECT * FROM bq.fin/**/.ue_src), c AS (SELECT 1 ` 3) SELECT * FROM b",
    "SELECT * FROM bq\u200b.fin.ue_src",
    "SELECT * FROM bq\u2060.fin.ue_src",
    "SELECT * FROM bq\ufeff.fin.ue_src",
    "SELECT * FROM bq/**/\u200b.fin.ue_src",
    'SELECT * FROM "bq"\u200b.fin.ue_src',
    'SELECT * FROM bq\u200b."fin"."ue_src"',
    "SELECT * FROM bq\u00a0.fin.ue_src",
    "SELECT * FROM bq\u3000.fin.ue_src",
    "SELECT * FROM bq.\u200bfin.ue_src",
]

INTERNAL_HIDDEN_REFERENCE_PAYLOADS = [
    "SELECT 1 AS z -- c\r, * FROM users",
    "SELECT 1 -- it's\n, * FROM users -- '",
    "SELECT 1 /* /* */ ' */, * FROM users -- '",
    'SELECT 1 AS "--x", * FROM users',
    "WITH u AS (SELECT 1 `'`--') SELECT * FROM users\n",
    "WITH u AS (SELECT 1 `'`') SELECT * FROM users -- '",
    "SELECT E'a'\n'b\\'' AS x, * FROM users -- '",
    "SELECT e'a' -- c\n  'b\\'' AS x, * FROM users -- '",
]

LOCAL_CATALOG_HIDDEN_REFERENCE_PAYLOADS = [
    "SELECT E'a'\n'b\\'' AS x, * FROM secret.main.t -- '",
    "SELECT E'a'\r\n-- c\n'b\\'' AS x, * FROM secret.main.t -- '",
    "SELECT * FROM secret\u200b.main.t",
    "SELECT * FROM secret\u2060.main.t",
    "SELECT * FROM secret\ufeff.main.t",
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

    def _reader(*_a, **_k):
        conn = duckdb.connect(":memory:")
        snapshot_local_views(conn)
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
        "SELECT `--`, 2 AS visible FROM t",
        "SELECT `/*`, 2 AS visible FROM t -- */",
        "SELECT `'`, 2 AS visible FROM t -- '",
        "SELECT `$$`, 2 AS visible FROM t -- $$",
        "SELECT 1 ` 2, x FROM t /* ` */",
    ],
)
def test_backticks_read_differently_by_duckdb_and_a_backtick_quoting_engine_are_refused(sql):
    with pytest.raises(_AmbiguousSqlQuotingError):
        _scan_and_mask_sql(sql, mask_comments=True, strict=True)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM `my-proj.ds.tbl` WHERE a = 'x' -- note",
        "SELECT `my col`, `it` FROM `proj`.`ds`.`tbl` /* c */ WHERE b = $$y$$",
        "SELECT * FROM `proj.ds.tbl` WHERE c = 'a`b'",
        "SELECT 1 ` 2",
    ],
)
def test_ordinary_backtick_sql_is_masked_as_duckdb_reads_it(sql):
    assert _scan_and_mask_sql(sql, mask_comments=True, strict=True) == _lexer_mask(sql, comments=True)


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
    *("'", "''", "E'", "N'", "U&", "\\", '"', "`", "``", "\u00e9"),
    *("--", "/*", "*/", "\n", "\r", "\t", " "),
    *("'\n'", "' -- c\n '", "'\r\n--c\n'", "E'a'\n'"),
    *(",", "+", "*", "/", "-", "::", "~", "!", "@", "|", "%", "^", "&", "<", ">", "=", "(", ")", ";", ":"),
]

_QUOTING_FRAGMENTS = ("'", "`", "--", "/*", "*/", "$$", "\n", "E'", "\\'", "'\n'", "\u200b")


def _char_index(sql: str, byte_offset: int) -> int:
    return len(sql.encode()[:byte_offset].decode())


def _lexer_mask(sql: str, *, comments: bool) -> str | None:
    out = list(sql)
    for span in duckdb_sql_spans(sql):
        if not span.closed:
            return None
        if span.kind == "literal" or (span.kind == "comment" and comments):
            out[span.start : span.end] = " " * (span.end - span.start)
    return "".join(out)


def test_literal_boundaries_agree_with_duckdb_tokenizer():
    rng = random.Random(1729)
    checked = 0
    for _ in range(4000):
        sql = "SELECT " + "".join(rng.choice(_FRAGMENTS) for _ in range(rng.randint(1, 14)))
        masked = _lexer_mask(sql, comments=True)
        literals_only = _lexer_mask(sql, comments=False)
        if masked is None or literals_only is None:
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


def test_guard_mask_never_hides_a_token_duckdb_reads_as_code():
    rng = random.Random(1730)
    checked = 0
    for _ in range(4000):
        sql = "SELECT " + "".join(rng.choice(_FRAGMENTS) for _ in range(rng.randint(1, 14)))
        try:
            masked = _scan_and_mask_sql(sql, mask_comments=True, strict=True)
        except (_UnterminatedSqlLiteralError, _AmbiguousSqlQuotingError):
            continue
        for offset, kind in duckdb.tokenize(sql):
            if kind not in (duckdb.token_type.string_const, duckdb.token_type.comment):
                assert masked[_char_index(sql, offset)] != " ", sql
        checked += 1
    assert checked > 1000


_READ_TEMPLATES = (
    "WITH u AS (SELECT 1 {a}) SELECT * FROM secret_tbl {b}",
    "WITH u AS (SELECT 1 {a}), v AS (SELECT * FROM secret_tbl {b}) SELECT * FROM v",
    "SELECT 1 {a}, * FROM secret_tbl {b}",
)


def _parsed_table_names(node, found: set[str]) -> set[str]:
    if isinstance(node, dict):
        if node.get("type") == "BASE_TABLE" and isinstance(node.get("table_name"), str):
            found.add(node["table_name"].lower())
        for value in node.values():
            _parsed_table_names(value, found)
    elif isinstance(node, list):
        for value in node:
            _parsed_table_names(value, found)
    return found


def _statements_duckdb_parses_as_reading_secret_tbl(seed: int, count: int):
    rng = random.Random(seed)
    conn = duckdb.connect(":memory:")
    for _ in range(count):
        if rng.random() < 0.7:
            a = "".join(rng.choice(_QUOTING_FRAGMENTS) for _ in range(rng.randint(2, 6)))
            b = "".join(rng.choice(_QUOTING_FRAGMENTS) for _ in range(rng.randint(0, 3)))
        else:
            a = "".join(rng.choice(_FRAGMENTS) for _ in range(rng.randint(0, 6)))
            b = "".join(rng.choice(_FRAGMENTS) for _ in range(rng.randint(0, 4)))
        sql = rng.choice(_READ_TEMPLATES).format(a=a, b=b)
        document = json.loads(conn.execute("SELECT json_serialize_sql(?)", [sql]).fetchone()[0])
        if not document.get("error") and "secret_tbl" in _parsed_table_names(document, set()):
            yield sql


def test_guard_mask_keeps_every_table_duckdb_parses_visible():
    checked = 0
    for sql in _statements_duckdb_parses_as_reading_secret_tbl(seed=1731, count=60_000):
        try:
            masked = _scan_and_mask_sql(sql, mask_comments=True, strict=True)
        except (_UnterminatedSqlLiteralError, _AmbiguousSqlQuotingError):
            continue
        assert "secret_tbl" in masked, sql
        checked += 1
    assert checked > 2000


def test_internal_noise_strip_keeps_every_table_duckdb_parses_visible():
    from connectors.internal.access import _strip_sql_noise

    checked = 0
    for sql in _statements_duckdb_parses_as_reading_secret_tbl(seed=1732, count=60_000):
        assert "secret_tbl" in _strip_sql_noise(sql), sql
        checked += 1
    assert checked > 2000


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT 1 AS x$$, * FROM users -- $$",
        "SELECT 1 AS x$tag$, * FROM users -- $tag$",
        "SELECT 1_$$, * FROM users -- $$",
        "SELECT 1 AS z -- '$$'\n, x$$, * FROM users -- $$",
        *INTERNAL_HIDDEN_REFERENCE_PAYLOADS,
    ],
)
def test_internal_denylist_sees_a_reference_duckdb_reads(sql):
    from connectors.internal.access import _sensitive_table_reference, _strip_sql_noise

    assert _sensitive_table_reference(_strip_sql_noise(sql), ["users"]) == "users"


def test_internal_routing_sees_an_alias_after_an_identifier_ending_in_dollars():
    from connectors.internal.access import INTERNAL_TABLES, find_internal_refs

    alias = INTERNAL_TABLES[0].registry_id
    assert find_internal_refs(f"SELECT 1 AS x$$, * FROM {alias} -- $$") == [alias]


@pytest.mark.parametrize(
    "template",
    [
        "SELECT 1 AS z -- c\r, * FROM {alias}",
        "SELECT 1 -- it's\n, * FROM {alias} -- '",
        "WITH u AS (SELECT 1 `'`--') SELECT * FROM {alias}\n",
    ],
)
def test_internal_routing_sees_an_alias_duckdb_reads(template):
    from connectors.internal.access import INTERNAL_TABLES, find_internal_refs

    alias = INTERNAL_TABLES[0].registry_id
    assert find_internal_refs(template.format(alias=alias)) == [alias]


@pytest.mark.parametrize("sql", INTERNAL_HIDDEN_REFERENCE_PAYLOADS)
def test_internal_payload_reaches_duckdb_as_a_table_read(sql):
    conn = duckdb.connect(":memory:")
    conn.execute(f"CREATE TABLE users AS SELECT '{SECRET}' AS secret")
    assert SECRET in str(conn.execute(sql).fetchall())


@pytest.fixture
def local_catalog_conn(tmp_path):
    conn = duckdb.connect(":memory:")
    conn.execute(f"ATTACH '{tmp_path / f'{uuid.uuid4().hex}.duckdb'}' AS secret")
    conn.execute(f"CREATE TABLE secret.main.t AS SELECT '{SECRET}' AS secret")
    yield conn
    conn.close()


@pytest.mark.parametrize("sql", LOCAL_CATALOG_HIDDEN_REFERENCE_PAYLOADS)
def test_local_catalog_payload_reaches_duckdb_as_a_table_read(sql, local_catalog_conn):
    assert SECRET in str(local_catalog_conn.execute(sql).fetchall())


@pytest.mark.parametrize("sql", LOCAL_CATALOG_HIDDEN_REFERENCE_PAYLOADS)
def test_local_catalog_payload_is_refused_without_a_grant(sql, local_catalog_conn):
    from fastapi import HTTPException

    from app.api.query import _enforce_non_admin_sql_rbac, _relation_names_test
    from src.sql_gate import Refusal, parse_sql, refusal_to_http

    with pytest.raises(HTTPException) as refused:
        parsed = parse_sql(sql, max_bytes=1 << 20)
        if isinstance(parsed, Refusal):
            raise refusal_to_http(parsed)
        _enforce_non_admin_sql_rbac(local_catalog_conn, sql.lower(), [], _relation_names_test(parsed))
    assert refused.value.status_code in (400, 403)


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT E'a'\n'zz\\'' AS visible",
        "SELECT E'a' \t-- c\n\f'zz\\'' AS visible",
        "SELECT E'a'\n'zz'\n'c\\'' AS visible",
        "SELECT E'a'\r'zz\\'' AS visible",
    ],
)
def test_an_e_string_continued_on_the_next_line_keeps_backslash_escapes(sql):
    assert duckdb.connect(":memory:").execute(sql).fetchall()
    masked = _scan_and_mask_sql(sql, mask_comments=True, strict=True)
    assert "zz" not in masked
    assert "visible" in masked


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT E'a' 'zz\\' AS visible",
        "SELECT E'a'/* x */\n'zz\\' AS visible",
        "SELECT E'a'\n/* x */'zz\\' AS visible",
        "SELECT 'a'\n'zz\\' AS visible",
    ],
)
def test_only_a_newline_continues_an_e_string(sql):
    masked = _scan_and_mask_sql(sql, mask_comments=True, strict=True)
    assert "zz" not in masked
    assert "visible" in masked


def test_a_continued_e_string_is_accepted_end_to_end(ungranted_bq_table):
    r = _post(ungranted_bq_table, "SELECT E'a'\n'b\\'' AS x")
    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [["ab'"]]


def test_the_guard_mask_reads_unicode_spaces_as_duckdb_does():
    assert _scan_and_mask_sql("SELECT * FROM bq\u200b.fin.ue_src", mask_comments=True, strict=True) == (
        "SELECT * FROM bq .fin.ue_src"
    )
