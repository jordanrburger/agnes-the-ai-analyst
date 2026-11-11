from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
BASELINE = REPO / "tests" / "colour_ratchet_baseline.json"
ROOTS = (REPO / "app" / "web" / "static", REPO / "app" / "web" / "templates", REPO / "web" / "src")
SUFFIXES = {".css", ".html", ".js", ".ts", ".tsx"}
SKIP_DIRS = {"spa", "vendor", "node_modules", "fonts"}
GENERATED = {REPO / "app" / "web" / "static" / "css" / "colour-scales.css"}

LITERAL = re.compile(
    r"(?<![&\w-])#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{1}|[0-9a-fA-F]{3}|[0-9a-fA-F]{5})?\b"
    r"|\b(?:rgba?|hsla?|hwb|lab|lch|oklab|oklch)\((?!\s*var\()"
)
COMMENTS = re.compile(r"/\*.*?\*/|\{#.*?#\}|<!--.*?-->", re.DOTALL)


def _skipped(path: Path) -> bool:
    if path in GENERATED or not path.is_file() or path.suffix not in SUFFIXES:
        return True
    if SKIP_DIRS.intersection(path.parts) or path.name.endswith(".min.js"):
        return True
    return path.name.endswith((".test.ts", ".test.tsx", ".stories.tsx"))


def count(path: Path) -> int:
    text = COMMENTS.sub("", path.read_text(encoding="utf-8", errors="ignore"))
    return len(LITERAL.findall(text))


def counts() -> dict[str, int]:
    found: dict[str, int] = {}
    for root in ROOTS:
        for path in sorted(root.rglob("*")):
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
    print(sum(current.values()), "hard-coded colours in", len(current), "files")


if __name__ == "__main__":
    main()
