from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASELINE = REPO / "tests" / "inline_style_ratchet_baseline.json"
ROOT = REPO / "web" / "src"
SUFFIXES = {".ts", ".tsx"}
INLINE_STYLE = re.compile(r"style=\{\{")


def _skipped(path: Path) -> bool:
    if not path.is_file() or path.suffix not in SUFFIXES or "node_modules" in path.parts:
        return True
    return path.name.endswith((".test.ts", ".test.tsx", ".stories.tsx"))


def count(path: Path) -> int:
    return len(INLINE_STYLE.findall(path.read_text(encoding="utf-8", errors="ignore")))


def counts() -> dict[str, int]:
    found: dict[str, int] = {}
    for path in sorted(ROOT.rglob("*")):
        if _skipped(path):
            continue
        n = count(path)
        if n:
            found[str(path.relative_to(REPO))] = n
    return found


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    current = counts()
    if args.write:
        BASELINE.write_text(json.dumps(current, indent=1, sort_keys=True) + "\n")
    print(sum(current.values()), "inline styles in", len(current), "files")


if __name__ == "__main__":
    main()
