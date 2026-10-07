from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _outcome(result, parsed_type, function_allowed) -> str:
    if not isinstance(result, parsed_type):
        return result.code
    if result.catalog_listing:
        return "sql_catalog_metadata"
    if any(not function_allowed(f.name, f.kind) for f in result.functions):
        return "sql_function_not_allowed"
    return "parsed"


def main(path: str) -> None:
    sys.path.insert(0, str(ROOT))
    from src.sql_gate.functions import function_allowed
    from src.sql_gate.parse import ParsedSql, parse_sql

    counts: collections.Counter[str] = collections.Counter()
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            preview = (json.loads(line).get("params") or {}).get("sql_preview") or ""
            if len(preview) >= 200:
                counts["not_replayable_truncated"] += 1
                continue
            result = parse_sql(preview, max_bytes=256 * 1024)
            counts[_outcome(result, ParsedSql, function_allowed)] += 1
    for key, value in counts.most_common():
        print(f"{value:8d}  {key}")


if __name__ == "__main__":
    main(sys.argv[1])
