from __future__ import annotations

import datetime
import json
import os
import sys
import time
from pathlib import Path

import duckdb
import pytest

import src.artifacts.fetch_sql as fetch_sql
from src.artifacts import fetch_sql_child
from src.artifacts.fetch_sql import encode_tables, run_child, run_fetch_sql
from src.artifacts.live_data import _json_cell

LIMITS = {"max_result_bytes": 5242880, "max_rows_per_query": 5000}
RESOURCE_ERRORS = {"sql_resource_limit", "sql_timeout"}
linux_only = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="isolated SQL runs only on Linux")

ISSUES = {
    "name": "issues",
    "columns": [
        {"name": "state", "type": "VARCHAR"},
        {"name": "points", "type": "BIGINT"},
        {"name": "score", "type": "DOUBLE"},
        {"name": "open", "type": "BOOLEAN"},
        {"name": "opened", "type": "DATE"},
        {"name": "updated_at", "type": "TIMESTAMP"},
        {"name": "meta", "type": "JSON"},
    ],
    "rows": [
        ("open", 3, 1.5, True, datetime.date(2026, 1, 1), datetime.datetime(2026, 1, 2, 3, 4, 5), {"k": "a"}),  # noqa: DTZ001
        ("open", 5, 2.5, True, "2026-01-03", "2026-01-04T00:00:00+02:00", {"k": "b"}),
        ("closed", 8, None, False, None, None, None),
    ],
}


def _deadline(seconds: float = 30.0) -> float:
    return time.monotonic() + seconds


def _run(tables, queries, *, seconds: float = 30.0, limits=LIMITS):
    return run_fetch_sql(tables, queries, deadline=_deadline(seconds), limits=limits)


def _direct(tables, sql: str, *, max_rows: int = 100, seconds: float = 30.0) -> dict:
    out = run_child(
        encode_tables(tables),
        [{"name": "q", "sql": sql, "max_rows": max_rows}],
        deadline=_deadline(seconds),
        max_result_bytes=LIMITS["max_result_bytes"],
    )
    return out["q"]


def _one_col(name: str, kind: str, rows: list) -> dict:
    return {"name": name, "columns": [{"name": "v", "type": kind}], "rows": [(r,) for r in rows]}


@linux_only
def test_group_by_over_typed_table():
    out = _run(
        [ISSUES],
        [
            {
                "name": "by_state",
                "sql": "SELECT state, count(*) AS n, sum(points) AS pts FROM issues GROUP BY state ORDER BY state",
            },
            {
                "name": "typed",
                "sql": "SELECT min(opened) AS first, max(updated_at) AS last, sum(score) AS s, "
                "count(*) FILTER (WHERE open) AS o, string_agg(meta->>'k', ',' ORDER BY meta->>'k') AS ks "
                "FROM issues",
            },
        ],
    )
    took = out["by_state"].pop("duration_ms")
    assert isinstance(took, int) and took >= 0
    assert out["by_state"] == {
        "columns": ["state", "n", "pts"],
        "rows": [["closed", 1, 8], ["open", 2, 8]],
        "row_count": 2,
        "truncated": False,
    }
    assert out["typed"]["rows"] == [["2026-01-01", "2026-01-03 22:00:00", 4.0, 2, "a,b"]]


@linux_only
def test_empty_table_keeps_declared_columns():
    out = _run(
        [_one_col("items", "BIGINT", [])],
        [{"name": "n", "sql": "SELECT count(*) AS n, sum(v) AS total FROM items"}],
    )
    assert out["n"]["rows"] == [[0, None]]


@linux_only
@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM read_text('/etc/passwd')",
        "SELECT * FROM glob('/etc/*')",
        "ATTACH '/tmp/agnes-fetch-sql-probe.db' AS probe",
        "INSTALL httpfs",
        "COPY (SELECT 1) TO '/tmp/agnes-fetch-sql-probe.csv'",
    ],
)
def test_file_and_extension_access_refused_by_guard_and_child(sql):
    tables = [_one_col("t", "BIGINT", [1])]
    guarded = _run(tables, [{"name": "q", "sql": sql}])["q"]
    assert guarded["error"] == "sql_refused"
    direct = _direct(tables, sql)
    assert direct["error"] == "sql_error"
    assert "root:" not in direct["message"]
    assert not Path("/tmp/agnes-fetch-sql-probe.csv").exists()
    assert not Path("/tmp/agnes-fetch-sql-probe.db").exists()


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM read_csv('/etc/passwd')",
        "SELECT * FROM read_text('/etc/passwd')",
        "SELECT * FROM glob('/etc/*')",
        "ATTACH '/tmp/agnes-fetch-sql-probe.db' AS probe",
        "INSTALL httpfs",
        "LOAD httpfs",
        "COPY (SELECT 1) TO '/tmp/agnes-fetch-sql-probe.csv'",
        "SET enable_external_access = true",
        "SET lock_configuration = false",
        "SET temp_directory = '/tmp'",
    ],
)
def test_engine_configuration_is_closed_and_locked(sql):
    con = fetch_sql_child.connect()
    try:
        with pytest.raises(duckdb.Error):
            con.execute(sql)
        assert con.execute("SELECT current_setting('enable_external_access')").fetchone() == (False,)
    finally:
        con.close()
    assert not Path("/tmp/agnes-fetch-sql-probe.csv").exists()


@linux_only
def test_only_one_select_statement_runs_in_child():
    tables = [_one_col("t", "BIGINT", [1])]
    assert _direct(tables, "SELECT 1; SELECT 2")["error"] == "sql_error"
    assert _direct(tables, "SET enable_external_access = true")["error"] == "sql_error"
    assert _direct(tables, "CREATE TABLE x AS SELECT 1")["error"] == "sql_error"


@linux_only
def test_hostile_values_are_data():
    hostile = ["'); DROP TABLE t; --", '" FROM t; SELECT 1 --', "$$; ATTACH '/etc' $$", "\\x00 ?"]
    out = _run(
        [_one_col("t", "VARCHAR", hostile)],
        [
            {"name": "values", "sql": "SELECT v FROM t ORDER BY v"},
            {"name": "count", "sql": "SELECT count(*) FROM t"},
        ],
    )
    assert [r[0] for r in out["values"]["rows"]] == sorted(hostile)
    assert out["count"]["rows"] == [[len(hostile)]]


@pytest.mark.parametrize(
    "table",
    [
        {"name": 't"; DROP TABLE x; --', "columns": [{"name": "v", "type": "BIGINT"}], "rows": []},
        {"name": "t", "columns": [{"name": "user.login", "type": "VARCHAR"}], "rows": []},
        {"name": "t", "columns": [{"name": "v\n", "type": "VARCHAR"}], "rows": []},
        {"name": "t", "columns": [{"name": "v", "type": "BLOB"}], "rows": []},
        {"name": "t", "columns": [{"name": "v", "type": "BIGINT"}, {"name": "v", "type": "BIGINT"}], "rows": []},
    ],
)
def test_hostile_identifiers_and_types_refused_in_parent(table):
    out = _run([table], [{"name": "q", "sql": "SELECT 1"}])
    assert out["q"]["error"] == "fetch_sql_invalid_input"


def _amounts(*values) -> dict:
    return _one_col("money", "DECIMAL(18,2)", list(values))


def test_a_decimal_column_is_created_exact_in_the_sql_child():
    import decimal

    tables = encode_tables([_amounts(*[decimal.Decimal("0.10")] * 10, None)])
    assert tables[0]["rows"][0] == ["0.10"]
    con = duckdb.connect()
    fetch_sql_child.load_tables(con, tables)
    assert con.execute("SELECT typeof(v), sum(v), count(*) FROM money GROUP BY 1").fetchall() == [
        ("DECIMAL(18,2)", decimal.Decimal("1.00"), 11)
    ]


@linux_only
def test_a_decimal_column_sums_exactly_through_the_isolated_child():
    import decimal

    out = _run([_amounts(*[decimal.Decimal("0.10")] * 10)], [{"name": "q", "sql": "SELECT sum(v) AS total FROM money"}])
    assert out["q"]["rows"] == [["1.00"]]


@pytest.mark.parametrize(("kind", "value"), [("DECIMAL(18,2)", 0.1), ("DECIMAL(18,2)", "0.10"), ("DECIMAL(39,2)", 1)])
def test_a_decimal_column_takes_only_exact_decimals_of_a_valid_shape(kind, value, monkeypatch):
    monkeypatch.setattr(fetch_sql, "run_child", lambda *a, **k: pytest.fail("child must not start"))
    out = _run([_one_col("t", kind, [value])], [{"name": "q", "sql": "SELECT v FROM t"}])
    assert out["q"]["error"] == "fetch_sql_invalid_input"


@linux_only
def test_child_validates_identifiers_itself():
    bad = [{"name": "T; --", "columns": [{"name": "v", "type": "BIGINT"}], "rows": []}]
    out = run_child(bad, [{"name": "q", "sql": "SELECT 1", "max_rows": 1}], deadline=_deadline(), max_result_bytes=4096)
    assert out["q"]["error"] == "fetch_sql_invalid_input"


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("DOUBLE", float("nan")),
        ("DOUBLE", float("inf")),
        ("BIGINT", True),
        ("BIGINT", 2**63),
        ("VARCHAR", b"bytes"),
        ("VARCHAR", "\ud800"),
        ("DATE", "not a date"),
        ("TIMESTAMP", datetime.date(2026, 1, 1)),
        ("JSON", {"x": float("nan")}),
        ("JSON", {"x": object()}),
        ("DOUBLE", 10**400),
        ("TIMESTAMP", "0001-01-01T00:00:00+01:00"),
        ("TIMESTAMP", "9999-12-31T23:59:59-01:00"),
    ],
)
def test_unstorable_values_refused_before_running(kind, value, monkeypatch):
    monkeypatch.setattr(fetch_sql, "run_child", lambda *a, **k: pytest.fail("child must not start"))
    out = _run([_one_col("t", kind, [value])], [{"name": "q", "sql": "SELECT v FROM t"}])
    assert out["q"]["error"] == "fetch_sql_invalid_input"
    assert "nan" not in out["q"]["message"].lower()


@linux_only
def test_duckdb_error_names_the_column_without_a_traceback():
    out = _run([_one_col("t", "BIGINT", [1])], [{"name": "q", "sql": "SELECT missing_column FROM t"}])
    assert out["q"]["error"] == "sql_error"
    assert "missing_column" in out["q"]["message"]
    assert "Traceback" not in out["q"]["message"]


@linux_only
def test_failing_query_does_not_hide_the_others():
    out = _run(
        [_one_col("t", "BIGINT", [1, 2])],
        [
            {"name": "bad", "sql": "SELECT nope FROM t"},
            {"name": "good", "sql": "SELECT sum(v) FROM t"},
        ],
    )
    assert out["bad"]["error"] == "sql_error"
    assert out["good"]["rows"] == [[3]]


@linux_only
def test_memory_bomb_returns_clean_error():
    out = _run(
        [_one_col("t", "BIGINT", [1])],
        [{"name": "q", "sql": "SELECT length(string_agg(repeat('x', 1000000), '')) FROM range(5000)"}],
        seconds=20,
    )
    assert out["q"]["error"] in RESOURCE_ERRORS
    assert "Traceback" not in out["q"]["message"]


@linux_only
def test_cpu_loop_is_killed_at_the_deadline_and_leaves_no_process(monkeypatch):
    started = []
    real_start = fetch_sql.start_child

    def recording_start(argv, workdir):
        proc = real_start(argv, workdir)
        started.append((proc, workdir))
        return proc

    monkeypatch.setattr(fetch_sql, "start_child", recording_start)
    out = _run(
        [_one_col("t", "BIGINT", [1])],
        [{"name": "q", "sql": "SELECT sum(a.range * b.range) FROM range(1000000000) a, range(1000000000) b"}],
        seconds=3,
    )
    assert out["q"]["error"] in RESOURCE_ERRORS
    [(proc, workdir)] = started
    assert proc.poll() is not None
    with pytest.raises(ProcessLookupError):
        os.killpg(proc.pid, 0)
    assert not Path(workdir).exists()


def test_expired_deadline_never_starts_a_child(monkeypatch):
    monkeypatch.setattr(fetch_sql, "encode_tables", lambda *a, **k: pytest.fail("nothing must be encoded"))
    monkeypatch.setattr(fetch_sql, "start_child", lambda *a, **k: pytest.fail("child must not start"))
    monkeypatch.setattr(fetch_sql, "isolation_available", lambda: True)
    out = run_fetch_sql(
        [_one_col("t", "BIGINT", [1])],
        [{"name": "q", "sql": "SELECT 1"}],
        deadline=time.monotonic() - 1,
        limits=LIMITS,
    )
    assert out["q"]["error"] == "sql_timeout"


def test_isolation_unavailable_off_linux_fails_closed(monkeypatch):
    monkeypatch.setattr(fetch_sql.sys, "platform", "darwin")
    monkeypatch.setattr(fetch_sql, "start_child", lambda *a, **k: pytest.fail("child must not start"))
    out = _run([_one_col("t", "BIGINT", [1])], [{"name": "q", "sql": "SELECT 1"}])
    assert out["q"]["error"] == "sql_isolation_unavailable"


@linux_only
def test_child_fails_closed_when_limits_cannot_be_applied(monkeypatch):
    monkeypatch.setattr(fetch_sql, "CHILD_OPEN_FILES", 2**40)
    out = _run([_one_col("t", "BIGINT", [1])], [{"name": "q", "sql": "SELECT 1"}])
    assert out["q"]["error"] == "sql_isolation_unavailable"


@linux_only
def test_child_env_carries_no_parent_secrets(monkeypatch, tmp_path):
    monkeypatch.setenv("AGNES_FAKE_SECRET", "s3cr3t-value")
    proc = fetch_sql.start_child(
        [sys.executable, "-I", "-c", "import os, json, sys; sys.stdout.write(json.dumps(dict(os.environ)))"],
        str(tmp_path),
    )
    stdout, _ = proc.communicate(timeout=60)
    env = json.loads(stdout)
    assert "s3cr3t-value" not in stdout.decode()
    assert set(env) <= {"PATH", "LANG", "TMPDIR", "HOME", "LC_CTYPE", "OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS"}
    assert env["TMPDIR"] == str(tmp_path)
    out = _run([_one_col("t", "BIGINT", [1])], [{"name": "q", "sql": "SELECT getenv('AGNES_FAKE_SECRET') AS v"}])
    assert "s3cr3t-value" not in json.dumps(out)


@linux_only
def test_output_caps_refuse_a_partial_result():
    table = _one_col("t", "VARCHAR", ["x" * 100 for _ in range(1000)])
    out = _run(
        [table],
        [
            {"name": "bytes", "sql": "SELECT v FROM t"},
            {"name": "rows", "sql": "SELECT v FROM t", "max_rows": 10},
            {"name": "exact", "sql": "SELECT v FROM t LIMIT 10", "max_rows": 10},
        ],
        limits={"max_result_bytes": 8192, "max_rows_per_query": 5000},
    )
    assert out["bytes"]["error"] == "result_too_large" and "8192 byte" in out["bytes"]["message"]
    assert "rows" not in out["bytes"]
    assert out["rows"]["error"] == "row_cap_exceeded" and "more than 10 rows" in out["rows"]["message"]
    assert "rows" not in out["rows"]
    assert out["exact"]["row_count"] == 10 and out["exact"]["truncated"] is False


@linux_only
def test_oversized_column_names_do_not_bypass_the_result_cap():
    out = _run(
        [_one_col("t", "BIGINT", [1])],
        [{"name": "q", "sql": f'SELECT 1 AS "{"x" * 10000}"'}],
        limits={"max_result_bytes": 3072, "max_rows_per_query": 5000},
    )
    assert out["q"]["error"] == "sql_output_too_large"
    assert len(json.dumps(out)) < 3072


@linux_only
def test_result_decoded_after_the_deadline_is_a_timeout(monkeypatch):
    real_parse = fetch_sql._parse_results
    late = []

    def parse_then_expire(*args, **kwargs):
        late.append(True)
        return real_parse(*args, **kwargs)

    monkeypatch.setattr(fetch_sql, "_parse_results", parse_then_expire)
    monkeypatch.setattr(fetch_sql, "_now", lambda: time.monotonic() + (10_000 if late else 0))
    out = _run([_one_col("t", "BIGINT", [1])], [{"name": "q", "sql": "SELECT v FROM t"}])
    assert late
    assert out["q"] == {"error": "sql_timeout", "message": "the SQL step did not finish before the run deadline"}


@linux_only
@pytest.mark.parametrize(
    ("ending", "expected"),
    [
        ("os.kill(os.getpid(), signal.SIGSEGV)", "sql_resource_limit"),
        ("os._exit(1)", "sql_child_failed"),
    ],
)
def test_child_that_dies_after_printing_rows_returns_no_rows(ending, expected, monkeypatch, tmp_path):
    script = tmp_path / "fake_child.py"
    body = json.dumps({"results": {"q": {"columns": ["v"], "rows": [[1]], "row_count": 1, "truncated": False}}})
    script.write_text(
        f"import os, signal, sys\nsys.stdin.buffer.read()\nsys.stdout.write({body!r})\nsys.stdout.flush()\n{ending}\n"
    )
    monkeypatch.setattr(fetch_sql, "_CHILD_SCRIPT", script)
    out = _run([_one_col("t", "BIGINT", [1])], [{"name": "q", "sql": "SELECT v FROM t"}])
    assert out["q"]["error"] == expected
    assert "rows" not in out["q"]


CELL_SQL = (
    "SELECT [1, 2] AS l, {'a': 1, 'b': 'x'} AS s, MAP {'k': 1} AS m, "
    "TIMESTAMP '2026-01-02 03:04:05' AS ts, DATE '2026-01-02' AS d, '\\x00ab'::BLOB AS b, "
    "1.50::DECIMAL(4, 2) AS dec, 'nan'::DOUBLE AS n, uuid '00000000-0000-0000-0000-000000000001' AS u"
)


@linux_only
def test_result_cells_match_the_catalog_serialization():
    out = _direct([_one_col("t", "BIGINT", [1])], CELL_SQL)
    con = fetch_sql_child.connect()
    try:
        expected = [_json_cell(v) for v in con.execute(CELL_SQL).fetchone()]
    finally:
        con.close()
    assert out["rows"] == [expected]
    assert out["rows"][0][3] == "2026-01-02 03:04:05"


def test_memory_limit_is_read_back(monkeypatch):
    con = fetch_sql_child.connect()
    try:
        assert con.execute("SELECT current_setting('memory_limit')").fetchone() == (
            fetch_sql_child.EXPECTED_MEMORY_LIMIT,
        )
    finally:
        con.close()
    monkeypatch.setattr(fetch_sql_child, "DUCKDB_MEMORY_LIMIT", "512MiB")
    with pytest.raises(fetch_sql_child.ChildFailure):
        fetch_sql_child.connect()


@pytest.mark.parametrize("expires_during", ["workdir", "spawn"])
def test_deadline_passing_before_spawn_is_a_timeout(expires_during, monkeypatch):
    expired = []
    created = []
    real_mkdtemp = fetch_sql.tempfile.mkdtemp

    def mkdtemp(*args, **kwargs):
        created.append(real_mkdtemp(*args, **kwargs))
        if expires_during == "workdir":
            expired.append(True)
        return created[-1]

    def start(*args, **kwargs):
        if expires_during == "workdir":
            pytest.fail("child must not start after the deadline")
        expired.append(True)
        raise OSError("spawn failed")

    monkeypatch.setattr(fetch_sql, "isolation_available", lambda: True)
    monkeypatch.setattr(fetch_sql.tempfile, "mkdtemp", mkdtemp)
    monkeypatch.setattr(fetch_sql, "start_child", start)
    monkeypatch.setattr(fetch_sql, "_now", lambda: time.monotonic() + (10_000 if expired else 0))
    out = _run([_one_col("t", "BIGINT", [1])], [{"name": "q", "sql": "SELECT 1"}])
    assert out["q"]["error"] == "sql_timeout"
    assert created and not Path(created[0]).exists()
