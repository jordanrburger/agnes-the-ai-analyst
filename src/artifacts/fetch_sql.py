from __future__ import annotations

import datetime
import decimal
import json
import logging
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

from src.artifacts import row_cap
from src.artifacts.errors import ArtifactError
from src.artifacts.queries import HARD_MAX_ROWS, NAME_RE, _sql_error, decimal_type

logger = logging.getLogger(__name__)
_now = time.monotonic

SQL_TYPES = frozenset({"VARCHAR", "BIGINT", "DOUBLE", "BOOLEAN", "DATE", "TIMESTAMP", "JSON"})
CHILD_ADDRESS_SPACE_HEADROOM_BYTES = 1024 * 1024 * 1024
CHILD_OPEN_FILES = 32
MAX_COLUMNS = 64
_CHILD_SCRIPT = Path(__file__).with_name("fetch_sql_child.py")
_RESULT_FRAME_BYTES = 1024
_OUTPUT_SLACK_BYTES = 65536
_STDERR_KEEP_BYTES = 65536
_READ_CHUNK = 65536
_JOIN_SECONDS = 2.0
_MAX_MESSAGE_CHARS = 2000
_INT64_MIN = -(2**63)
_INT64_MAX = 2**63 - 1
_RESOURCE_SIGNALS = frozenset(
    int(getattr(signal, n)) for n in ("SIGXCPU", "SIGKILL", "SIGABRT", "SIGSEGV", "SIGBUS") if hasattr(signal, n)
)
_ERROR_CLASS_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_.]*(?:Error|Exception))\b")


class FetchSqlInputError(ValueError):
    pass


def _failure(code: str, message: str) -> dict[str, str]:
    return {"error": code, "message": message}


def _all_failed(names: list[str], code: str, message: str) -> dict[str, dict]:
    return {name: _failure(code, message) for name in names}


def _identifier(value: Any, what: str) -> str:
    if not isinstance(value, str) or not NAME_RE.fullmatch(value):
        raise FetchSqlInputError(f"{what} is not a valid name")
    return value


def _text(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise FetchSqlInputError(f"{where} must be text")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise FetchSqlInputError(f"{where} is not valid text") from None
    return value


def _timestamp(value: datetime.datetime) -> str:
    if value.tzinfo is not None:
        value = value.astimezone(datetime.UTC).replace(tzinfo=None)
    return value.isoformat()


def _encode(kind: str, value: Any, where: str) -> Any:
    if value is None:
        return None
    if kind == "VARCHAR":
        return _text(value, where)
    if kind == "BIGINT":
        if isinstance(value, bool) or not isinstance(value, int) or not _INT64_MIN <= value <= _INT64_MAX:
            raise FetchSqlInputError(f"{where} must be a 64-bit integer")
        return value
    if kind == "DOUBLE":
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise FetchSqlInputError(f"{where} must be a finite number")
        return float(value)
    if kind == "BOOLEAN":
        if not isinstance(value, bool):
            raise FetchSqlInputError(f"{where} must be a boolean")
        return value
    if kind == "DATE":
        if isinstance(value, str):
            try:
                value = datetime.date.fromisoformat(value)
            except ValueError:
                raise FetchSqlInputError(f"{where} must be an ISO date") from None
        if isinstance(value, datetime.datetime) or not isinstance(value, datetime.date):
            raise FetchSqlInputError(f"{where} must be a date")
        return value.isoformat()
    if kind == "TIMESTAMP":
        if isinstance(value, str):
            try:
                value = datetime.datetime.fromisoformat(value)
            except ValueError:
                raise FetchSqlInputError(f"{where} must be an ISO timestamp") from None
        if not isinstance(value, datetime.datetime):
            raise FetchSqlInputError(f"{where} must be a timestamp")
        return _timestamp(value)
    if kind != "JSON":
        if not isinstance(value, decimal.Decimal) or not value.is_finite():
            raise FetchSqlInputError(f"{where} must be an exact decimal")
        return format(value, "f")
    try:
        encoded = json.dumps(value, allow_nan=False, ensure_ascii=False)
    except (TypeError, ValueError):
        raise FetchSqlInputError(f"{where} is not a JSON value") from None
    return _text(encoded, where)


def encode_tables(tables: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if not isinstance(tables, list):
        raise FetchSqlInputError("tables must be a list")
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for table in tables:
        if not isinstance(table, dict):
            raise FetchSqlInputError("a table must be an object")
        name = _identifier(table.get("name"), "a table name")
        if name in seen:
            raise FetchSqlInputError(f"table {name} is declared twice")
        seen.add(name)
        columns = table.get("columns")
        if not isinstance(columns, list) or not 1 <= len(columns) <= MAX_COLUMNS:
            raise FetchSqlInputError(f"table {name} must declare 1 to {MAX_COLUMNS} columns")
        declared: list[dict[str, str]] = []
        for column in columns:
            if not isinstance(column, dict):
                raise FetchSqlInputError(f"a column of table {name} must be an object")
            column_name = _identifier(column.get("name"), f"a column name of table {name}")
            kind = column.get("type")
            if not isinstance(kind, str) or (kind not in SQL_TYPES and decimal_type(kind) is None):
                raise FetchSqlInputError(f"column {name}.{column_name} has an unsupported type")
            if any(c["name"] == column_name for c in declared):
                raise FetchSqlInputError(f"column {name}.{column_name} is declared twice")
            declared.append({"name": column_name, "type": kind})
        rows = table.get("rows")
        if not isinstance(rows, list):
            raise FetchSqlInputError(f"table {name} must carry a row list")
        width = len(declared)
        encoded_rows: list[list[Any]] = []
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) != width:
                raise FetchSqlInputError(f"a row of table {name} does not match its {width} columns")
            encoded_row: list[Any] = []
            for column, value in zip(declared, row, strict=True):
                where = f"column {name}.{column['name']}"
                try:
                    encoded_row.append(_encode(column["type"], value, where))
                except (OverflowError, ValueError) as exc:
                    if isinstance(exc, FetchSqlInputError):
                        raise
                    raise FetchSqlInputError(f"{where} holds a value that cannot be stored") from None
            encoded_rows.append(encoded_row)
        out.append({"name": name, "columns": declared, "rows": encoded_rows})
    return out


def _row_cap(query: dict[str, Any], limits: dict) -> int:
    instance_cap = min(int(limits["max_rows_per_query"]), HARD_MAX_ROWS)
    declared = query.get("max_rows")
    if declared is None:
        return instance_cap
    if isinstance(declared, bool) or not isinstance(declared, int) or declared < 1:
        raise FetchSqlInputError("max_rows must be a positive integer")
    return min(declared, instance_cap)


def isolation_available() -> bool:
    if not sys.platform.startswith("linux"):
        return False
    try:
        import resource
    except ImportError:
        return False
    return all(hasattr(resource, n) for n in ("RLIMIT_AS", "RLIMIT_CPU", "RLIMIT_NOFILE", "RLIMIT_FSIZE"))


def child_env(workdir: str) -> dict[str, str]:
    return {
        "PATH": os.defpath,
        "LANG": "C.UTF-8",
        "TMPDIR": workdir,
        "HOME": workdir,
        "OPENBLAS_NUM_THREADS": "1",
        "OMP_NUM_THREADS": "1",
    }


def start_child(argv: list[str], workdir: str) -> subprocess.Popen:
    return subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=child_env(workdir),
        cwd=workdir,
        close_fds=True,
        start_new_session=True,
    )


def _kill_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def _scrubbed_stderr(stderr: bytes) -> str:
    lines = [line.strip() for line in stderr.decode("utf-8", "replace").splitlines() if line.strip()]
    for line in reversed(lines):
        match = _ERROR_CLASS_RE.match(line)
        if match:
            return match.group(1)
    return "none"


class _Pump:
    def __init__(self, proc: subprocess.Popen, payload: bytes, output_cap: int) -> None:
        self.proc = proc
        self.payload = payload
        self.output_cap = output_cap
        self.stdout = bytearray()
        self.stderr = bytearray()
        self.overflow = False
        self.threads = [
            threading.Thread(target=self._write, daemon=True),
            threading.Thread(target=self._read_stdout, daemon=True),
            threading.Thread(target=self._read_stderr, daemon=True),
        ]

    def start(self) -> None:
        for thread in self.threads:
            thread.start()

    def join(self) -> None:
        for thread in self.threads:
            thread.join(_JOIN_SECONDS)

    def _write(self) -> None:
        stream = self.proc.stdin
        if stream is None:
            return
        try:
            stream.write(self.payload)
        except (BrokenPipeError, OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except (BrokenPipeError, OSError, ValueError):
                pass

    def _read_stdout(self) -> None:
        stream = self.proc.stdout
        if stream is None:
            return
        try:
            while chunk := os.read(stream.fileno(), _READ_CHUNK):
                self.stdout.extend(chunk)
                if len(self.stdout) > self.output_cap:
                    self.overflow = True
                    _kill_group(self.proc)
                    return
        except (OSError, ValueError):
            return

    def _read_stderr(self) -> None:
        stream = self.proc.stderr
        if stream is None:
            return
        try:
            while chunk := os.read(stream.fileno(), _READ_CHUNK):
                room = _STDERR_KEEP_BYTES - len(self.stderr)
                if room > 0:
                    self.stderr.extend(chunk[:room])
        except (OSError, ValueError):
            return


def _parse_results(raw: bytes, names: list[str], max_result_bytes: int) -> tuple[str, dict[str, dict]] | None:
    try:
        parsed = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    fatal = parsed.get("fatal")
    if isinstance(fatal, dict):
        code, message = fatal.get("error"), fatal.get("message")
        if isinstance(code, str) and isinstance(message, str):
            return "fatal", _all_failed(names, code, message[:_MAX_MESSAGE_CHARS])
        return None
    results = parsed.get("results")
    if not isinstance(results, dict) or set(results) != set(names):
        return None
    out: dict[str, dict] = {}
    for name in names:
        entry = results[name]
        if not isinstance(entry, dict):
            return None
        took = _duration(entry)
        if "error" in entry:
            if not isinstance(entry.get("error"), str) or not isinstance(entry.get("message"), str):
                return None
            out[name] = {**_failure(entry["error"], entry["message"][:_MAX_MESSAGE_CHARS]), **took}
            continue
        columns, rows = entry.get("columns"), entry.get("rows")
        if not isinstance(columns, list) or not isinstance(rows, list) or not isinstance(entry.get("truncated"), bool):
            return None
        result = {"columns": columns, "rows": rows, "row_count": len(rows), "truncated": entry["truncated"]}
        if len(json.dumps(result, allow_nan=False)) > max_result_bytes:
            result = _failure("sql_output_too_large", "the result exceeded the size limit")
        out[name] = {**result, **took}
    return "results", out


def _duration(entry: dict) -> dict[str, int]:
    value = entry.get("duration_ms")
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return {}
    return {"duration_ms": value}


def run_child(
    tables: list[dict[str, Any]],
    queries: list[dict[str, Any]],
    *,
    deadline: float,
    max_result_bytes: int,
) -> dict[str, dict]:
    names = [q["name"] for q in queries]
    if not names:
        return {}
    if not isolation_available():
        return _all_failed(names, "sql_isolation_unavailable", "isolated SQL needs a Linux host")
    remaining = deadline - _now()
    if remaining <= 0:
        return _all_failed(names, "sql_timeout", "the run reached its deadline before the SQL step")
    per_query = max(1, max_result_bytes - _RESULT_FRAME_BYTES)
    total = per_query * len(names)
    payload = json.dumps(
        {"tables": tables, "queries": queries, "max_result_bytes": per_query, "max_total_bytes": total},
        allow_nan=False,
    ).encode("utf-8")
    output_cap = total + _OUTPUT_SLACK_BYTES + len(names) * (_MAX_MESSAGE_CHARS * 6 + _RESULT_FRAME_BYTES)
    cpu_seconds = max(1, math.ceil(remaining))
    argv = [
        sys.executable,
        "-I",
        "-B",
        str(_CHILD_SCRIPT),
        str(CHILD_ADDRESS_SPACE_HEADROOM_BYTES),
        str(cpu_seconds),
        str(CHILD_OPEN_FILES),
    ]
    if _now() >= deadline:
        return _all_failed(names, "sql_timeout", "the run reached its deadline before the SQL step")
    workdir = tempfile.mkdtemp(prefix="agnes-fetch-sql-")
    proc: subprocess.Popen | None = None
    try:
        if _now() >= deadline:
            return _all_failed(names, "sql_timeout", "the run reached its deadline before the SQL step")
        try:
            proc = start_child(argv, workdir)
        except OSError:
            if _now() >= deadline:
                return _all_failed(names, "sql_timeout", "the run reached its deadline before the SQL step")
            return _all_failed(names, "sql_isolation_unavailable", "the isolated SQL process could not start")
        pump = _Pump(proc, payload, output_cap)
        pump.start()
        timed_out = False
        try:
            proc.wait(timeout=max(0.0, deadline - _now()))
        except subprocess.TimeoutExpired:
            timed_out = True
        _kill_group(proc)
        proc.wait()
        pump.join()
        returncode = proc.returncode
        if timed_out or _now() > deadline:
            return _all_failed(names, "sql_timeout", "the SQL step did not finish before the run deadline")
        if pump.overflow:
            return _all_failed(names, "sql_output_too_large", "the SQL results exceeded the size limit")
        parsed = _parse_results(bytes(pump.stdout), names, max_result_bytes)
        if _now() > deadline:
            return _all_failed(names, "sql_timeout", "the SQL step did not finish before the run deadline")
        if parsed is not None and (returncode == 0 or parsed[0] == "fatal"):
            return parsed[1]
        logger.warning(
            "fetch SQL child failed with %s (stderr %d bytes: %s)",
            returncode,
            len(pump.stderr),
            _scrubbed_stderr(bytes(pump.stderr)),
        )
        if returncode < 0 and -returncode in _RESOURCE_SIGNALS:
            return _all_failed(names, "sql_resource_limit", "the SQL step exceeded its memory or CPU limit")
        return _all_failed(names, "sql_child_failed", "the SQL step failed")
    finally:
        if proc is not None and proc.poll() is None:
            _kill_group(proc)
            proc.wait()
        shutil.rmtree(workdir, ignore_errors=True)


def run_fetch_sql(
    tables: list[dict[str, Any]],
    queries: list[dict[str, Any]],
    *,
    deadline: float,
    limits: dict,
) -> dict[str, dict]:
    if not isinstance(queries, list) or not all(isinstance(q, dict) for q in queries):
        raise FetchSqlInputError("queries must be a list of objects")
    names: list[str] = []
    for query in queries:
        name = _identifier(query.get("name"), "a query name")
        if name in names:
            raise FetchSqlInputError(f"query {name} is declared twice")
        names.append(name)
    if _now() >= deadline:
        return _all_failed(names, "sql_timeout", "the run reached its deadline before the SQL step")
    try:
        encoded = encode_tables(tables)
        prepared: list[dict[str, Any]] = []
        results: dict[str, dict] = {}
        for name, query in zip(names, queries, strict=True):
            sql = query.get("sql")
            if not isinstance(sql, str) or not sql.strip():
                raise FetchSqlInputError(f"query {name} has no SQL")
            max_rows = _row_cap(query, limits)
            refusal = _sql_error(sql)
            if refusal is not None:
                results[name] = _failure("sql_refused", refusal)
                continue
            prepared.append({"name": name, "sql": sql, "max_rows": max_rows})
    except FetchSqlInputError as exc:
        return _all_failed(names, "fetch_sql_invalid_input", str(exc))
    budget = int(limits["max_result_bytes"])
    results.update(run_child(encoded, prepared, deadline=deadline, max_result_bytes=budget))
    for query in prepared:
        ran = results[query["name"]]
        results[query["name"]] = {**_whole(query["name"], ran, query["max_rows"], budget), **_duration(ran)}
    return {name: results[name] for name in names}


def _whole(name: str, result: dict, cap: int, budget: int) -> dict:
    if "error" in result:
        return result
    try:
        row_cap.check(name, int(result["row_count"]), bool(result["truncated"]), cap, budget)
    except ArtifactError as exc:
        return _failure(exc.code, exc.message)
    return result
