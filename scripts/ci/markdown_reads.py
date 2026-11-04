#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

FORMAT_VERSION = 2


def tracked_markdown(root: Path) -> list[str]:
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.md"], cwd=root, capture_output=True, check=True
    ).stdout.decode("utf-8")
    return sorted(path for path in listing.split("\0") if path)


def _directories(paths: list[str]) -> set[str]:
    directories = {"."}
    for path in paths:
        parts = path.split("/")[:-1]
        directories.update("/".join(parts[:depth]) for depth in range(1, len(parts) + 1))
    return directories


def _table(keys: set[str] | list[str]) -> dict[str, set[str]]:
    return {key: set() for key in keys}


def build(reads_dir: Path, root: Path, commit: str) -> dict:
    parts = sorted(reads_dir.rglob("*.json"))
    if not parts:
        raise ValueError(f"{reads_dir} holds no recorded markdown reads")
    markdown = tracked_markdown(root)
    readers, listers = _table(markdown), _table(_directories(markdown))
    for part in parts:
        recorded = json.loads(part.read_text(encoding="utf-8"))
        for table, key in ((readers, "reads"), (listers, "listings")):
            for path, tests in recorded.get(key, {}).items():
                if path in table:
                    table[path].update(tests)
    return {
        "version": FORMAT_VERSION,
        "commit": commit,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        "readers": {path: sorted(tests) for path, tests in sorted(readers.items())},
        "listers": {path: sorted(tests) for path, tests in sorted(listers.items()) if tests},
    }


def load(path: Path) -> dict:
    reads = json.loads(path.read_text(encoding="utf-8"))
    if reads.get("version") != FORMAT_VERSION:
        raise ValueError(f"{path}: markdown reads version {reads.get('version')!r}, expected {FORMAT_VERSION}")
    if not reads.get("commit"):
        raise ValueError(f"{path}: no measured commit")
    for table in ("readers", "listers"):
        if not isinstance(reads.get(table), dict):
            raise TypeError(f"{path}: the {table} table is not a mapping")
    return reads


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Combine the markdown reads scripts/ci/markdown_reads_plugin.py recorded into one table."
    )
    parser.add_argument("--reads", type=Path, required=True, help="Directory holding the recorded *.json parts.")
    parser.add_argument("--out", type=Path, required=True, help="Where to write the combined JSON table.")
    parser.add_argument("--root", type=Path, default=Path(), help="Checkout the reads were recorded in.")
    parser.add_argument("--commit", required=True, help="Commit the reads were recorded at.")
    args = parser.parse_args(argv)
    try:
        reads = build(args.reads, args.root.resolve(), args.commit)
    except ValueError as error:
        print(f"markdown_reads: {error}", file=sys.stderr)
        return 1
    args.out.write_text(json.dumps(reads, separators=(",", ":")), encoding="utf-8")
    read = sum(1 for tests in reads["readers"].values() if tests)
    pairs = sum(len(tests) for tests in reads["readers"].values())
    print(
        f"markdown_reads: {len(reads['readers'])} tracked markdown files, {read} read by a test, {pairs} file-test pairs, "
        f"{len(reads['listers'])} directories listed by a test"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
