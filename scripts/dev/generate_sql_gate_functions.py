from __future__ import annotations

from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "src" / "sql_gate"


def main() -> None:
    from src.sql_gate.functions import GATE_EXTENSIONS, TABLE_FUNCTION_ALLOWLIST

    conn = duckdb.connect()
    for extension in GATE_EXTENSIONS:
        conn.execute(f"LOAD {extension}")
    denied = {line.strip().lower() for line in (GATE / "functions_denied.txt").read_text().splitlines() if line.strip()}
    rows = conn.execute("SELECT lower(function_name), function_type FROM duckdb_functions()").fetchall()
    table_like = {name for name, kind in rows if kind in ("table", "pragma", "table_macro")}
    allowed = {name for name, kind in rows if kind in ("scalar", "aggregate", "macro")} - denied
    allowed |= TABLE_FUNCTION_ALLOWLIST - denied
    denied |= table_like - allowed - TABLE_FUNCTION_ALLOWLIST
    (GATE / "functions_allowed.txt").write_text("".join(f"{name}\n" for name in sorted(allowed)))
    (GATE / "functions_denied.txt").write_text("".join(f"{name}\n" for name in sorted(denied)))


if __name__ == "__main__":
    main()
