from __future__ import annotations

import contextlib
import json
import sys
from pathlib import Path

from src.duckdb_conn import _open_duckdb
from src.ingest.spreadsheet import SpreadsheetTypeMismatch, SpreadsheetUnreadable, XlsxWorkbook, _open_typed_xlsx


def main() -> None:
    job = json.load(sys.stdin)
    path, parquet = Path(job["path"]), Path(job["parquet"])
    result: dict[str, str | tuple[str, ...]]
    try:
        with _open_duckdb(":memory:") as con, contextlib.closing(XlsxWorkbook(path)) as workbook:
            con.execute("LOAD excel")
            con.execute("SET threads=2; SET memory_limit='256MB'")
            con.execute("SET temp_directory=?", [str(parquet.parent / "spill")])
            reader = _open_typed_xlsx(con, path, job["sheet"], job["column_types"], workbook)
            con.execute(f"COPY (SELECT * FROM {reader.relation}) TO ? (FORMAT PARQUET)", [str(parquet)])
    except SpreadsheetTypeMismatch as exc:
        result = {"incompatible": str(exc)}
    except SpreadsheetUnreadable as exc:
        result = {"unreadable": str(exc)}
    else:
        result = {"fallback_columns": reader.fallback_columns}
    json.dump(result, sys.stdout)


if __name__ == "__main__":
    main()
