from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASELINE = REPO / "tests" / "inline_style_ratchet_baseline.json"
ROOT = REPO / "web" / "src"
SUFFIXES = {".ts", ".tsx"}
INLINE_STYLE = re.compile(r"style=\{\{")
FIX = (
    "Use a @keboola/design or pattern prop, or a tw: class on the design scale; keep inline only a value "
    "computed at runtime"
)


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


def problems(baseline: dict[str, int], current: dict[str, int]) -> list[str]:
    found: list[str] = []
    grew = {path: (baseline[path], n) for path, n in current.items() if path in baseline and n > baseline[path]}
    if grew:
        found.append(f"inline style={{{{…}}}} added (baseline, now): {grew}. {FIX}.")
    added = {path: n for path, n in current.items() if path not in baseline}
    vanished = sum(n for path, n in baseline.items() if path not in current)
    if sum(added.values()) > vanished:
        found.append(
            f"inline style={{{{…}}}} in files the baseline doesn't know: {added}. {FIX} "
            "(a renamed file keeps its count from the file it replaced)."
        )
    total, ceiling = sum(current.values()), sum(baseline.values())
    if total > ceiling:
        found.append(f"{total} inline styles, above the baseline of {ceiling}. {FIX}.")
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    current = counts()
    print(sum(current.values()), "inline styles in", len(current), "files")
    if args.write:
        BASELINE.write_text(json.dumps(current, indent=1, sort_keys=True) + "\n")
        return 0
    found = problems(json.loads(BASELINE.read_text()), current)
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        return 1
    if sum(current.values()) < sum(json.loads(BASELINE.read_text()).values()):
        print("Fewer than the baseline: lock the gain in with python scripts/inline_style_ratchet.py --write")
    return 0


if __name__ == "__main__":
    sys.exit(main())
