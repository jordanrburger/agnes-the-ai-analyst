from __future__ import annotations

import contextlib
import os
import random
import subprocess
import sys
import time

import pytest
from fastapi import HTTPException

import app.api.query as query_mod
from scripts.benchmarks.googlesql import CASES, check_case
from src.googlesql_lexer import googlesql_hidden_spans
from src.googlesql_reading import googlesql_reading_agrees

DIVERGENT_PUSHDOWN_STATEMENTS = [
    "SELECT 'a\\' /*' AS x FROM bq.ds.secret -- */",
    "SELECT 1 # /*\nFROM bq.ds.secret -- */",
]

DIVERGENT_STATEMENTS_OVER_A_REGISTERED_TABLE = [
    "SELECT 'a\\' /*' AS x FROM events -- */ FROM events",
    "SELECT * FROM events WHERE note = 'a\\' /*' FROM bq.ds.secret -- */",
]

ORDINARY_PUSHDOWN_STATEMENTS = [
    "SELECT * FROM events",
    "SELECT COUNT(*) FROM events WHERE country = 'CZ'",
    "SELECT country, COUNT(*) AS n FROM events WHERE event_date >= DATE '2026-01-01' GROUP BY 1 ORDER BY 2 DESC",
    "SELECT * FROM bq.pub.events WHERE name = 'O''Brien'",
    'SELECT * FROM bq."pub"."events" LIMIT 10',
    "SELECT * FROM `data-project.pub.events` WHERE ts >= TIMESTAMP '2026-01-01 00:00:00 UTC'",
    "SELECT e.* FROM `data-project.pub.events` AS e JOIN events f USING (id)",
    "-- top countries\nSELECT country FROM events /* recent only */ WHERE d > CURRENT_DATE() - 7",
    'SELECT * FROM events WHERE country = "CZ"',
    "SELECT * FROM events WHERE REGEXP_CONTAINS(url, r'^https://')",
    "SELECT CAST(x AS INT64) FROM events WHERE note IS NOT NULL",
    (
        "WITH recent AS (SELECT * FROM events WHERE d > DATE_SUB(CURRENT_DATE(), INTERVAL 30 DAY)) "
        "SELECT COUNT(*) FROM recent"
    ),
    "SELECT '#not a comment', '--nor this', '/* nor this */' FROM events",
    "SELECT * FROM events -- trailing comment with 'quote'\n",
    "SELECT * FROM events /* it's fine */",
    "SELECT * FROM events WHERE note = 'multi\nline'",
]

_REMOTE_ROW = {
    "id": "bq.pub.events",
    "name": "events",
    "source_type": "bigquery",
    "query_mode": "remote",
    "bucket": "pub",
    "source_table": "events",
}


class _FakeRepo:
    def __init__(self, rows):
        self._rows = rows

    def list_by_source(self, source_type):
        return [r for r in self._rows if r.get("source_type") == source_type]

    def list_all(self):
        return list(self._rows)

    def find_by_bq_path(self, dataset, table):
        for r in self._rows:
            if r.get("bucket") == dataset and r.get("source_table") == table:
                return r
        return None


class _Projects:
    data = "data-project"
    billing = "data-project"


class _Bq:
    projects = _Projects()


@pytest.fixture
def pushdown_planner(monkeypatch):
    monkeypatch.setattr(query_mod, "table_registry_repo", lambda: _FakeRepo([_REMOTE_ROW]))
    monkeypatch.setattr(query_mod, "get_bq_access", lambda: _Bq())
    return query_mod._bq_remote_execution_plan


@pytest.mark.parametrize("sql", DIVERGENT_PUSHDOWN_STATEMENTS)
def test_divergent_statement_passes_the_duckdb_reading_guards(sql):
    query_mod._assert_select_only(sql.lower())
    assert "secret" not in query_mod._mask_comments_for_path_scan(sql)
    assert "secret" not in query_mod._mask_sql_for_guard(sql, mask_comments=True)


@pytest.mark.parametrize("sql", DIVERGENT_PUSHDOWN_STATEMENTS)
def test_divergent_statement_is_refused_before_the_rewrite(pushdown_planner, monkeypatch, sql):
    rewritten: list[str] = []
    monkeypatch.setattr(
        query_mod,
        "_rewrite_bq_table_refs_to_native",
        lambda user_sql, *a, **k: rewritten.append(user_sql) or user_sql,
    )
    with pytest.raises(HTTPException) as exc:
        pushdown_planner(sql, None)
    assert exc.value.status_code == 400
    assert exc.value.detail["reason"] == "bq_sql_read_differently"
    assert rewritten == []


@pytest.mark.parametrize("sql", ORDINARY_PUSHDOWN_STATEMENTS)
def test_ordinary_bigquery_sql_is_still_pushed_down(pushdown_planner, sql):
    _rewritten, did_rewrite, _billing, inner = pushdown_planner(sql, None)
    assert did_rewrite is True
    assert inner is not None


@pytest.fixture
def ungranted_analyst_with_bigquery(seeded_app, monkeypatch):
    from src.db import get_system_db
    from src.repositories.table_registry import TableRegistryRepository

    sys_conn = get_system_db()
    try:
        TableRegistryRepository(sys_conn).register(
            id="bq.pub.events",
            name="events",
            source_type="bigquery",
            bucket="pub",
            source_table="events",
            query_mode="remote",
        )
    finally:
        sys_conn.close()
    monkeypatch.setattr(query_mod, "get_bq_access", lambda: _Bq())
    monkeypatch.setattr(query_mod, "_bq_dry_run_bytes", lambda *a, **k: 1024, raising=False)
    pushed: list[str] = []

    def _record(user_sql, *a, **k):
        pushed.append(user_sql)
        raise RuntimeError("statement reached the BigQuery rewrite")

    monkeypatch.setattr(query_mod, "_rewrite_bq_table_refs_to_native", _record)
    return seeded_app, pushed


@pytest.mark.parametrize("sql", DIVERGENT_PUSHDOWN_STATEMENTS)
def test_api_query_refuses_divergent_statement_before_bigquery(ungranted_analyst_with_bigquery, sql):
    app, pushed = ungranted_analyst_with_bigquery
    r = app["client"].post(
        "/api/query",
        json={"sql": sql},
        headers={"Authorization": f"Bearer {app['analyst_token']}"},
    )
    assert pushed == []
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["reason"] == "bq_sql_read_differently"


class _RecordingQuota:
    def check_daily_budget(self, user=None):
        pass

    @contextlib.contextmanager
    def acquire(self, user=None):
        yield

    def record_bytes(self, user=None, n=0):
        pass


@pytest.fixture
def dry_run_recorder(monkeypatch):
    sent: list[str] = []

    def _dry_run(_bq, sql, **_k):
        sent.append(sql)
        raise query_mod.BqAccessError("bq_bad_request", "Syntax error")

    monkeypatch.setattr(query_mod, "_bq_dry_run_bytes", _dry_run)
    monkeypatch.setattr(query_mod, "_rewrite_bq_table_refs_to_native", lambda user_sql, *a, **k: user_sql)
    return sent


@pytest.mark.parametrize("sql", DIVERGENT_STATEMENTS_OVER_A_REGISTERED_TABLE)
def test_admin_api_query_is_refused_before_any_dry_run(ungranted_analyst_with_bigquery, dry_run_recorder, sql):
    app, _pushed = ungranted_analyst_with_bigquery
    r = app["client"].post(
        "/api/query",
        json={"sql": sql},
        headers={"Authorization": f"Bearer {app['admin_token']}"},
    )
    assert dry_run_recorder == []
    assert r.status_code == 400, r.text
    assert r.json()["detail"]["reason"] == "bq_sql_read_differently"


@pytest.mark.parametrize("sql", DIVERGENT_STATEMENTS_OVER_A_REGISTERED_TABLE)
def test_admin_snapshot_from_query_is_refused_before_any_dry_run(
    ungranted_analyst_with_bigquery, dry_run_recorder, sql
):
    from src.db import get_system_db

    conn = get_system_db()
    try:
        with pytest.raises(HTTPException) as exc:
            query_mod.run_remote_select_to_arrow(
                conn, {"id": "admin1", "email": "admin@test.com"}, sql, _Bq(), _RecordingQuota()
            )
    finally:
        conn.close()
    assert dry_run_recorder == []
    assert exc.value.status_code == 400
    assert exc.value.detail["reason"] == "bq_sql_read_differently"


def _reference_googlesql_hidden(sql: str) -> bytearray:
    n = len(sql)
    hidden = bytearray(n)
    i = 0
    while i < n:
        ch = sql[i]
        start = i
        if ch == "#" or sql.startswith("--", i):
            while i < n and sql[i] not in "\r\n":
                i += 1
        elif sql.startswith("/*", i):
            i += 2
            while i < n and not sql.startswith("*/", i):
                i += 1
            i = min(i + 2, n)
        elif ch in "'\"`":
            triple = ch != "`" and sql.startswith(ch * 3, i)
            i += 3 if triple else 1
            while True:
                if i >= n:
                    break
                if sql[i] == "\\":
                    i += 3 if sql.startswith("\\\r\n", i) else 2
                    continue
                if triple and sql.startswith(ch * 3, i):
                    i += 3
                    break
                if not triple and sql[i] == ch:
                    i += 1
                    break
                if not triple and sql[i] in "\r\n":
                    i = n
                    break
                i += 1
            i = min(i, n)
            if ch == "`":
                continue
        else:
            i += 1
            continue
        hidden[start:i] = b"\x01" * (i - start)
    return hidden


_FRAGMENTS = [
    "'",
    '"',
    "`",
    "\\",
    "\\'",
    '\\"',
    "'''",
    '"""',
    "r'",
    'r"',
    "b'",
    "rb'",
    'br"',
    "#",
    "--",
    "/*",
    "*/",
    "$$",
    "''",
    "\n",
    "\r",
    " ",
    "x",
    "E'",
    ",",
    " FROM bq.ds.secret ",
]


def _random_statement(rng: random.Random) -> str:
    return "SELECT 1" + "".join(rng.choice(_FRAGMENTS) for _ in range(rng.randint(1, 14)))


def test_fast_lexer_matches_the_reference_reading():
    rng = random.Random(3454)
    for _ in range(20000):
        sql = _random_statement(rng)
        fast = bytearray(len(sql))
        for start, end in googlesql_hidden_spans(sql):
            fast[start:end] = b"\x01" * (end - start)
        assert fast == _reference_googlesql_hidden(sql), sql


def test_agreeing_readings_never_hide_a_bigquery_visible_reference_from_the_guard():
    rng = random.Random(1454)
    agreed = 0
    refused = 0
    for _ in range(20000):
        sql = _random_statement(rng)
        if not query_mod._googlesql_reading_agrees(sql):
            refused += 1
            continue
        agreed += 1
        google_hidden = _reference_googlesql_hidden(sql)
        guard_view = query_mod._scan_and_mask_sql(sql, mask_comments=True, strict=False)
        start = 0
        while (pos := sql.find("secret", start)) != -1:
            if not any(google_hidden[pos : pos + 6]):
                assert guard_view[pos : pos + 6] == "secret", sql
            start = pos + 1
    assert agreed > 1000
    assert refused > 1000


@pytest.mark.parametrize(
    ("sql", "expected"),
    [
        ("SELECT 'a\\'b' x", [(7, 13)]),
        ('SELECT "a\\"b" x', [(7, 13)]),
        ("SELECT r'a\\'b' x", [(8, 14)]),
        ("SELECT '''a'b''' x", [(7, 16)]),
        ('SELECT """a"b""" x', [(7, 16)]),
        ("SELECT 1 # c\nx", [(9, 12)]),
        ("SELECT 1 -- c\nx", [(9, 13)]),
        ("SELECT /* /* */ x", [(7, 15)]),
        ("SELECT `a#b` x", []),
        ("SELECT 'a\nb' x", [(7, 14)]),
    ],
)
def test_googlesql_hidden_spans(sql, expected):
    assert googlesql_hidden_spans(sql) == expected


@pytest.fixture(scope="module")
def local_googlesql_benchmark(request):
    config = request.config
    eligible = (
        config.getoption("--lane", default=None) == "impacted"
        and config.getoption("--shard-files", default=None) is None
        and not os.environ.get("CI")
        and not os.environ.get("GITHUB_ACTIONS")
        and sys.platform in {"darwin", "linux"}
        and query_mod._googlesql_reading_agrees is googlesql_reading_agrees
        and not any("::" in arg for arg in config.args)
    )
    status = None
    if eligible:
        selected = {
            item.callspec.params["case"]
            for item in request.session.items
            if item.parent is request.node
            and getattr(item, "originalname", None) == "test_googlesql_reading_check_is_linear"
        }
        if selected == set(CASES):
            from scripts.dev.googlesql_benchmark import BenchmarkTimeout, cache_directory, run

            try:
                status = run(config.rootpath, cache_directory())
            except BenchmarkTimeout as error:
                pytest.fail(str(error))
            except (OSError, SyntaxError, ValueError, subprocess.SubprocessError) as error:
                print(f"Running GoogleSQL cases directly: {error}", file=sys.stderr)
    yield status == 0
    if status:
        pytest.fail(f"The isolated GoogleSQL benchmark exited {status}. Its cases also ran directly.")


@pytest.mark.parametrize("case", CASES, ids=[unit for unit, _, _ in CASES])
def test_googlesql_reading_check_is_linear(case, request, local_googlesql_benchmark):
    if local_googlesql_benchmark and query_mod._googlesql_reading_agrees is googlesql_reading_agrees:
        request.node.user_properties.append(("googlesql_local_benchmark", "verified"))
        return
    started = time.process_time()
    try:
        check_case(*case, reading_agrees=query_mod._googlesql_reading_agrees)
    finally:
        request.node.user_properties.append(("googlesql_cpu_seconds", time.process_time() - started))
