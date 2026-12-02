from __future__ import annotations

import datetime
import decimal
import importlib.util
import json
import math
import os
import re
import resource
import sys
import time
import uuid
from typing import Any

import duckdb

_SQL_IDENT_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sql_ident.py")


def _load_quote_ident():
    spec = importlib.util.spec_from_file_location("_agnes_sql_ident", _SQL_IDENT_PATH)
    if spec is None or spec.loader is None:
        raise ImportError(_SQL_IDENT_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.quote_ident


quote_ident = _load_quote_ident()

NAME_RE = re.compile(r"\A[a-z][a-z0-9_]{0,63}\Z")
SQL_TYPES = frozenset({"VARCHAR", "BIGINT", "DOUBLE", "BOOLEAN", "DATE", "TIMESTAMP", "JSON"})
DECIMAL_TYPE_RE = re.compile(r"\ADECIMAL\(([1-9]\d?),(0|[1-9]\d?)\)\Z")
MAX_DECIMAL_PRECISION = 38
DUCKDB_MEMORY_LIMIT = "256MiB"
EXPECTED_MEMORY_LIMIT = "256.0 MiB"
MAX_MESSAGE_CHARS = 2000
_PARAMS_PER_INSERT = 2048
_FETCH_CHUNK = 512
_PRELOADED = (decimal.Decimal, uuid.UUID)
_EXPECTED_SETTINGS = {
    "enable_external_access": "false",
    "autoload_known_extensions": "false",
    "autoinstall_known_extensions": "false",
    "allow_community_extensions": "false",
    "allow_unsigned_extensions": "false",
    "python_enable_replacements": "false",
    "threads": "1",
    "temp_directory": "",
    "lock_configuration": "true",
    "TimeZone": "utc",
}


class ChildFailure(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def apply_limits(address_space: int, cpu_seconds: int, open_files: int) -> None:
    wanted = (
        (resource.RLIMIT_CORE, 0, 0),
        (resource.RLIMIT_AS, address_space, address_space),
        (resource.RLIMIT_CPU, cpu_seconds, cpu_seconds + 1),
        (resource.RLIMIT_FSIZE, 0, 0),
        (resource.RLIMIT_NOFILE, open_files, open_files),
    )
    for which, soft, hard in wanted:
        resource.setrlimit(which, (soft, hard))
    for which, soft, hard in wanted:
        if resource.getrlimit(which) != (soft, hard):
            raise OSError(f"resource limit {which} was not applied")


def stop_default_instance_threads() -> None:
    duckdb.default_connection().execute("SET threads = 1")


def address_space_in_use() -> int:
    with open("/proc/self/status") as status:
        for line in status:
            fields = line.split()
            if len(fields) == 3 and fields[0] == "VmSize:" and fields[1].isdigit() and fields[2] == "kB":
                return int(fields[1]) * 1024
    raise OSError("the process address space size is not available")


def connect() -> duckdb.DuckDBPyConnection:
    con = duckdb.connect(
        ":memory:",
        config={
            "temp_directory": "",
            "threads": 1,
            "memory_limit": DUCKDB_MEMORY_LIMIT,
            "autoload_known_extensions": False,
            "autoinstall_known_extensions": False,
            "allow_community_extensions": False,
            "allow_unsigned_extensions": False,
            "python_enable_replacements": False,
        },
    )
    con.execute("SET GLOBAL TimeZone = 'UTC'")
    con.execute("SET enable_external_access = false")
    con.execute("SET lock_configuration = true")
    names = [*_EXPECTED_SETTINGS, "memory_limit"]
    placeholders = ", ".join("?" for _ in names)
    actual = dict(
        con.execute(
            f"SELECT name, CAST(value AS VARCHAR) FROM duckdb_settings() WHERE name IN ({placeholders})", names
        ).fetchall()
    )
    expected_settings = {**_EXPECTED_SETTINGS, "memory_limit": EXPECTED_MEMORY_LIMIT.lower()}
    for name, expected in expected_settings.items():
        if str(actual.get(name, "")).lower() != expected:
            con.close()
            raise ChildFailure("sql_isolation_unavailable", f"the SQL engine setting {name} could not be applied")
    return con


def _identifier(name: Any) -> str:
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ChildFailure("fetch_sql_invalid_input", "a table or column name is not a valid identifier")
    return name


def _is_decimal(kind: Any) -> bool:
    match = DECIMAL_TYPE_RE.match(kind) if isinstance(kind, str) else None
    return match is not None and int(match[2]) <= int(match[1]) <= MAX_DECIMAL_PRECISION


def _decode(kind: str, value: Any) -> Any:
    if value is None:
        return None
    if kind not in SQL_TYPES:
        try:
            return decimal.Decimal(value)
        except decimal.InvalidOperation:
            raise ValueError("not a decimal") from None
    if kind == "DATE":
        return datetime.date.fromisoformat(value)
    if kind == "TIMESTAMP":
        return datetime.datetime.fromisoformat(value)
    return value


def load_tables(con: duckdb.DuckDBPyConnection, tables: list[dict[str, Any]]) -> None:
    seen: set[str] = set()
    for table in tables:
        name = _identifier(table.get("name"))
        table_sql = quote_ident(name)
        if name in seen:
            raise ChildFailure("fetch_sql_invalid_input", f"table {name} is declared twice")
        seen.add(name)
        columns = table.get("columns")
        if not isinstance(columns, list) or not columns:
            raise ChildFailure("fetch_sql_invalid_input", f"table {name} has no columns")
        kinds: list[str] = []
        column_sql: list[str] = []
        column_names: set[str] = set()
        for column in columns:
            column_name = _identifier(column.get("name"))
            kind = column.get("type")
            known = (isinstance(kind, str) and kind in SQL_TYPES) or _is_decimal(kind)
            if not known or column_name in column_names:
                raise ChildFailure("fetch_sql_invalid_input", f"table {name} has an invalid column declaration")
            column_names.add(column_name)
            kinds.append(kind)
            column_sql.append(f"{quote_ident(column_name)} {kind}")
        con.execute(f"CREATE TABLE {table_sql} ({', '.join(column_sql)})")
        rows = table.get("rows")
        if not isinstance(rows, list):
            raise ChildFailure("fetch_sql_invalid_input", f"table {name} has no row list")
        width = len(kinds)
        batch_rows = max(1, _PARAMS_PER_INSERT // width)
        row_sql = "(" + ", ".join("?" for _ in kinds) + ")"
        for start in range(0, len(rows), batch_rows):
            batch = rows[start : start + batch_rows]
            params: list[Any] = []
            for row in batch:
                if not isinstance(row, list) or len(row) != width:
                    raise ChildFailure("fetch_sql_invalid_input", f"a row of table {name} does not match its columns")
                params.extend(_decode(kind, value) for kind, value in zip(kinds, row, strict=True))
            con.execute(f"INSERT INTO {table_sql} VALUES {', '.join(row_sql for _ in batch)}", params)
        table["rows"] = None


def _cell(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return str(value)


def _message(exc: BaseException) -> str:
    text = str(exc).strip() or type(exc).__name__
    return text[:MAX_MESSAGE_CHARS]


def run_query(con: duckdb.DuckDBPyConnection, query: dict[str, Any], budget: list[int], per_query: int) -> dict:
    sql = query.get("sql")
    max_rows = query.get("max_rows")
    if not isinstance(sql, str) or isinstance(max_rows, bool) or not isinstance(max_rows, int) or max_rows < 1:
        return {"error": "fetch_sql_invalid_input", "message": "the query is malformed"}
    try:
        statements = con.extract_statements(sql)
        if len(statements) != 1 or statements[0].type != duckdb.StatementType.SELECT:
            return {"error": "sql_error", "message": "only a single SELECT statement is allowed"}
        cursor = con.execute(statements[0])
        columns = [str(d[0]) for d in cursor.description or []]
        size = len(json.dumps(columns))
        limit = min(per_query, budget[0])
        if size > limit:
            return {"error": "sql_output_too_large", "message": "the result's column names exceed the size limit"}
        rows: list[list[Any]] = []
        truncated = False
        while not truncated and len(rows) <= max_rows:
            chunk = cursor.fetchmany(min(_FETCH_CHUNK, max_rows + 1 - len(rows)))
            if not chunk:
                break
            for raw in chunk:
                if len(rows) >= max_rows:
                    truncated = True
                    break
                row = [_cell(v) for v in raw]
                cost = len(json.dumps(row, allow_nan=False)) + 2
                if size + cost > limit:
                    truncated = True
                    break
                size += cost
                rows.append(row)
    except duckdb.OutOfMemoryException as exc:
        return {"error": "sql_resource_limit", "message": _message(exc)}
    except duckdb.Error as exc:
        return {"error": "sql_error", "message": _message(exc)}
    except MemoryError:
        return {"error": "sql_resource_limit", "message": "the query ran out of memory"}
    except Exception as exc:
        return {"error": "sql_error", "message": _message(exc)}
    budget[0] -= size
    return {"columns": columns, "rows": rows, "row_count": len(rows), "truncated": truncated}


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, allow_nan=False))
    sys.stdout.flush()


def main(argv: list[str]) -> int:
    try:
        headroom, cpu_seconds, open_files = (int(a) for a in argv[1:4])
        stop_default_instance_threads()
        apply_limits(address_space_in_use() + headroom, cpu_seconds, open_files)
    except (OSError, ValueError, duckdb.Error) as exc:
        _emit({"fatal": {"error": "sql_isolation_unavailable", "message": _message(exc)}})
        return 3
    try:
        payload = json.loads(sys.stdin.buffer.read())
        tables = payload["tables"]
        queries = payload["queries"]
        per_query = int(payload["max_result_bytes"])
        budget = [int(payload["max_total_bytes"])]
        if not isinstance(tables, list) or not isinstance(queries, list):
            raise ChildFailure("fetch_sql_invalid_input", "the input is malformed")
        try:
            con = connect()
        except duckdb.Error as exc:
            raise ChildFailure("sql_isolation_unavailable", _message(exc)) from None
        try:
            load_tables(con, tables)
        except duckdb.OutOfMemoryException as exc:
            raise ChildFailure("sql_resource_limit", _message(exc)) from None
        except duckdb.Error as exc:
            raise ChildFailure("fetch_ingest_error", _message(exc)) from None
        except (ValueError, TypeError, AttributeError):
            raise ChildFailure("fetch_sql_invalid_input", "a fetch table could not be loaded") from None
        del payload, tables
        results: dict[str, Any] = {}
        for query in queries:
            name = query.get("name") if isinstance(query, dict) else None
            if not isinstance(name, str) or name in results:
                raise ChildFailure("fetch_sql_invalid_input", "a query name is missing or repeated")
            started = time.monotonic()
            result = run_query(con, query, budget, per_query)
            results[name] = {**result, "duration_ms": max(0, int(round((time.monotonic() - started) * 1000)))}
        con.close()
    except ChildFailure as exc:
        _emit({"fatal": {"error": exc.code, "message": exc.message[:MAX_MESSAGE_CHARS]}})
        return 0
    except MemoryError:
        _emit({"fatal": {"error": "sql_resource_limit", "message": "the SQL run ran out of memory"}})
        return 0
    except (KeyError, TypeError, ValueError):
        _emit({"fatal": {"error": "fetch_sql_invalid_input", "message": "the input is malformed"}})
        return 0
    _emit({"results": results})
    return 0


if __name__ == "__main__":
    exit_code = main(sys.argv)
    sys.stdout.flush()
    os._exit(exit_code)
