from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main(path: str) -> None:
    sys.path.insert(0, str(ROOT))
    from src.sql_gate.parse import ParsedSql, parse_sql

    counts: collections.Counter[str] = collections.Counter()
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            preview = (json.loads(line).get("params") or {}).get("sql_preview") or ""
            if len(preview) >= 200:
                counts["not_replayable_truncated"] += 1
                continue
            result = parse_sql(preview, max_bytes=256 * 1024)
            counts["parsed" if isinstance(result, ParsedSql) else result.code] += 1
    for key, value in counts.most_common():
        print(f"{value:8d}  {key}")


if __name__ == "__main__":
    main(sys.argv[1])
