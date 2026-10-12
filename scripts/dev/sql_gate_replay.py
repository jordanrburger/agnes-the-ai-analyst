from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PREVIEW_CAP = 200


def _outcome(result, parsed_type, function_allowed) -> str:
    if not isinstance(result, parsed_type):
        return result.code
    if result.catalog_listing:
        return "sql_catalog_metadata"
    if any(not function_allowed(f.name, f.kind) for f in result.functions):
        return "sql_function_not_allowed"
    return "parsed"


def replay(path: str) -> dict[str, collections.Counter[str]]:
    sys.path.insert(0, str(ROOT))
    from src.sql_gate.functions import function_allowed
    from src.sql_gate.parse import ParsedSql, parse_sql

    buckets: dict[str, collections.Counter[str]] = {
        "replayable": collections.Counter(),
        "ambiguous_200": collections.Counter(),
        "unavailable": collections.Counter(),
    }
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            preview = (json.loads(line).get("params") or {}).get("sql_preview")
            if not isinstance(preview, str) or not preview.strip():
                buckets["unavailable"]["sql_preview_missing"] += 1
                continue
            bucket = "replayable" if len(preview) < PREVIEW_CAP else "ambiguous_200"
            result = parse_sql(preview, max_bytes=256 * 1024)
            buckets[bucket][_outcome(result, ParsedSql, function_allowed)] += 1
    return buckets


def main(path: str) -> None:
    for bucket, counts in replay(path).items():
        print(f"{bucket}: {sum(counts.values())}")
        for key, value in counts.most_common():
            print(f"{value:8d}  {key}")


if __name__ == "__main__":
    main(sys.argv[1])
