from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GATE = ROOT / "src" / "sql_gate"
_SUBQUERY_KEYWORDS = re.compile(r"\b(select|from)\b", re.IGNORECASE)
_TOKEN = re.compile(r"[a-z_][a-z_0-9]*")


def _unsafe_macros(rows, banned: set[str]) -> set[str]:
    macros = {name: (definition or "") for name, kind, definition in rows if kind == "macro"}
    unsafe = {name for name, definition in macros.items() if _SUBQUERY_KEYWORDS.search(definition)}
    changed = True
    while changed:
        changed = False
        for name, definition in macros.items():
            if name in unsafe:
                continue
            if set(_TOKEN.findall(definition.lower())) & (banned | unsafe):
                unsafe.add(name)
                changed = True
    return unsafe


def main() -> None:
    sys.path.insert(0, str(ROOT))
    from src.duckdb_conn import _open_duckdb
    from src.sql_gate.functions import GATE_EXTENSIONS, TABLE_FUNCTION_ALLOWLIST

    conn = _open_duckdb(":memory:")
    for extension in GATE_EXTENSIONS:
        conn.execute(f"LOAD {extension}")
    denied = {line.strip().lower() for line in (GATE / "functions_denied.txt").read_text().splitlines() if line.strip()}
    rows = conn.execute(
        "SELECT lower(function_name), function_type, macro_definition FROM duckdb_functions()"
    ).fetchall()
    table_like = {name for name, kind, _ in rows if kind in ("table", "pragma", "table_macro")}
    denied |= _unsafe_macros(rows, denied | (table_like - TABLE_FUNCTION_ALLOWLIST))
    allowed = {name for name, kind, _ in rows if kind in ("scalar", "aggregate", "macro")} - denied
    allowed |= TABLE_FUNCTION_ALLOWLIST - denied
    denied |= table_like - allowed - TABLE_FUNCTION_ALLOWLIST
    (GATE / "functions_allowed.txt").write_text("".join(f"{name}\n" for name in sorted(allowed)))
    (GATE / "functions_denied.txt").write_text("".join(f"{name}\n" for name in sorted(denied)))


if __name__ == "__main__":
    main()
