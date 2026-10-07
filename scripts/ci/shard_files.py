#!/usr/bin/env python3
"""Print the test files one `test-shard` job runs, one per line.

- `ci.yml` passes these paths to pytest, so each xdist worker collects only its
  shard's files instead of the whole suite (pytest-split collects everything,
  then deselects 7/8 of it).
- Files are packed whole, largest first, onto the least-loaded shard. A file's
  weight is the sum of its tests' `.test_durations` entries; a file with no
  entries weighs the median of the measured files.
- Discovery mirrors pytest's defaults for this repo (`pytest.ini` sets neither
  `testpaths` nor `python_files`): `test_*.py` and `*_test.py` under the given
  roots, minus `--ignore`d paths and pytest's default `norecursedirs`.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import statistics
import sys
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

# pytest's default `norecursedirs` that can occur in this repo.
NORECURSE = (".*", "*.egg", "build", "dist", "node_modules", "venv")
PATTERNS = ("test_*.py", "*_test.py")


def discover(roots: list[str], ignore: list[str], base: Path = Path()) -> list[str]:
    ignored = [Path(p) for p in ignore]
    found = []
    for root in roots:
        for absolute in sorted((base / root).rglob("*.py")):
            path = absolute.relative_to(base)
            if not any(fnmatch.fnmatch(path.name, pattern) for pattern in PATTERNS):
                continue
            if any(fnmatch.fnmatch(part, pattern) for part in path.parent.parts for pattern in NORECURSE):
                continue
            if any(path == i or i in path.parents for i in ignored):
                continue
            found.append(path.as_posix())
    return found


def file_weights(files: list[str], durations: dict[str, float]) -> dict[str, float]:
    measured: dict[str, float] = defaultdict(float)
    for node_id, seconds in durations.items():
        measured[node_id.split("::", 1)[0]] += seconds
    known = [measured[f] for f in files if f in measured]
    fallback = statistics.median(known) if known else 1.0
    return {f: measured.get(f, fallback) for f in files}


def weights_for(
    roots: list[str], ignore: list[str], durations: dict[str, float], base: Path = Path()
) -> dict[str, float]:
    return file_weights(discover(roots, ignore, base), durations)


def restrict(weights: dict[str, float], only: Iterable[str]) -> dict[str, float]:
    wanted = set(only)
    return {path: weight for path, weight in weights.items() if path in wanted}


def pack(weights: dict[str, float], splits: int) -> list[list[str]]:
    shards: list[list[str]] = [[] for _ in range(splits)]
    loads = [0.0] * splits
    for path, weight in sorted(weights.items(), key=lambda kv: (-kv[1], kv[0])):
        lightest = loads.index(min(loads))
        shards[lightest].append(path)
        loads[lightest] += weight
    return [sorted(shard) for shard in shards]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--splits", type=int, required=True)
    parser.add_argument("--group", type=int, required=True, help="1-based shard index")
    parser.add_argument("--durations", default=".test_durations")
    parser.add_argument("--ignore", action="append", default=[])
    parser.add_argument("--only", help="file listing the test paths to shard; others are left out")
    parser.add_argument("roots", nargs="+")
    args = parser.parse_args(argv)
    if not 1 <= args.group <= args.splits:
        parser.error(f"--group must be within 1..{args.splits}")

    durations = json.loads(Path(args.durations).read_text())
    weights = weights_for(args.roots, args.ignore, durations)
    if args.only is not None:
        weights = restrict(weights, Path(args.only).read_text().split())
    shard = pack(weights, args.splits)[args.group - 1]
    sys.stdout.write("".join(f"{path}\n" for path in shard))
    return 0


if __name__ == "__main__":
    sys.exit(main())
