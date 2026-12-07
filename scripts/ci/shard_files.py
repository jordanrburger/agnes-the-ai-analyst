#!/usr/bin/env python3
"""Print the test files one `test-shard` job runs, one per line.

- `ci.yml` passes these paths to pytest, so each xdist worker collects only its
  shard's files instead of the whole suite (pytest-split collects everything,
  then deselects 7/8 of it).
- Files are packed whole, largest first, onto the least-loaded shard. A file's
  weight is the sum of its tests' `.test_durations` entries; a file with no
  entries weighs the median of the measured files.
- `--durations` names another weights file. A run that packs with it hands the
  same file to pytest as `--shard-durations`, because the root `conftest.py`
  recomputes which tests a chunk owns from the weights.
- Discovery mirrors pytest's defaults for this repo (`pytest.ini` sets neither
  `testpaths` nor `python_files`): `test_*.py` and `*_test.py` under the given
  roots, minus `--ignore`d paths and pytest's default `norecursedirs`.
"""

from __future__ import annotations

import argparse
import fnmatch
import json
import math
import statistics
import sys
import zlib
from collections import defaultdict
from collections.abc import Iterable
from pathlib import Path

# pytest's default `norecursedirs` that can occur in this repo.
NORECURSE = (".*", "*.egg", "build", "dist", "node_modules", "venv")
PATTERNS = ("test_*.py", "*_test.py")

SPLIT_FRACTION = 0.25
CHUNK_SEPARATOR = "#"
ID_SEPARATOR = "::"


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


def node_base(node_id: str) -> str:
    return node_id.split("[", 1)[0].split("|", 1)[0]


def is_test_id(entry: str) -> bool:
    return ID_SEPARATOR in entry


def id_weights(ids: Iterable[str], durations: dict[str, float]) -> dict[str, float]:
    by_id: dict[str, float] = defaultdict(float)
    per_file: dict[str, list[float]] = defaultdict(list)
    for node_id, seconds in durations.items():
        by_id[node_base(node_id)] += seconds
        per_file[node_id.split(ID_SEPARATOR, 1)[0]].append(seconds)
    every = [seconds for values in per_file.values() for seconds in values]
    overall = statistics.median(every) if every else 1.0
    weights: dict[str, float] = {}
    for entry in ids:
        if entry in by_id:
            weights[entry] = by_id[entry]
            continue
        siblings = per_file.get(entry.split(ID_SEPARATOR, 1)[0])
        weights[entry] = statistics.median(siblings) if siblings else overall
    return weights


def select_units(weights: dict[str, float], entries: Iterable[str], durations: dict[str, float]) -> dict[str, float]:
    entries = set(entries)
    files = restrict(weights, (entry for entry in entries if not is_test_id(entry)))
    ids = [
        entry
        for entry in entries
        if is_test_id(entry)
        and entry.split(ID_SEPARATOR, 1)[0] in weights
        and entry.split(ID_SEPARATOR, 1)[0] not in files
    ]
    return {**files, **id_weights(ids, durations)}


def weights_for(
    roots: list[str], ignore: list[str], durations: dict[str, float], base: Path = Path()
) -> dict[str, float]:
    return file_weights(discover(roots, ignore, base), durations)


def restrict(weights: dict[str, float], only: Iterable[str]) -> dict[str, float]:
    wanted = set(only)
    return {path: weight for path, weight in weights.items() if path in wanted}


def chunk_count(weight: float, budget: float, fraction: float = SPLIT_FRACTION) -> int:
    unit = budget * fraction
    if budget <= 0 or weight <= unit:
        return 1
    return math.ceil(weight / unit)


def file_node_weights(path: str, durations: dict[str, float]) -> dict[str, float]:
    prefix = f"{path}::"
    return {node_id: seconds for node_id, seconds in durations.items() if node_id.startswith(prefix)}


def assign_chunks(node_weights: dict[str, float], chunks: int) -> dict[str, int]:
    loads = [0.0] * chunks
    assignment: dict[str, int] = {}
    for node_id, seconds in sorted(node_weights.items(), key=lambda kv: (-kv[1], kv[0])):
        lightest = loads.index(min(loads))
        assignment[node_id] = lightest
        loads[lightest] += seconds
    return assignment


def chunk_of(node_id: str, assignment: dict[str, int], chunks: int) -> int:
    known = assignment.get(node_id)
    if known is not None:
        return known
    return zlib.crc32(node_id.encode()) % chunks


def chunk_entry(path: str, chunk: int, chunks: int) -> str:
    return f"{path}{CHUNK_SEPARATOR}{chunk + 1}/{chunks}"


def parse_entry(entry: str) -> tuple[str, int, int] | None:
    path, separator, rest = entry.partition(CHUNK_SEPARATOR)
    if not separator:
        return None
    index, _, total = rest.partition("/")
    chunks = int(total)
    chunk = int(index) - 1
    if not 0 <= chunk < chunks:
        raise ValueError(f"bad shard chunk entry {entry!r}")
    return path, chunk, chunks


def split_units(
    weights: dict[str, float], durations: dict[str, float], splits: int, fraction: float = SPLIT_FRACTION
) -> dict[str, float]:
    budget = sum(weights.values()) / splits
    units: dict[str, float] = {}
    for path, weight in weights.items():
        wanted = chunk_count(weight, budget, fraction)
        if wanted <= 1:
            units[path] = weight
            continue
        node_weights = file_node_weights(path, durations)
        chunks = min(wanted, len(node_weights))
        if chunks <= 1:
            units[path] = weight
            continue
        assignment = assign_chunks(node_weights, chunks)
        loads = [0.0] * chunks
        for node_id, chunk in assignment.items():
            loads[chunk] += node_weights[node_id]
        for chunk, load in enumerate(loads):
            units[chunk_entry(path, chunk, chunks)] = load
    return units


def pack(weights: dict[str, float], splits: int) -> list[list[str]]:
    shards: list[list[str]] = [[] for _ in range(splits)]
    loads = [0.0] * splits
    for path, weight in sorted(weights.items(), key=lambda kv: (-kv[1], kv[0])):
        lightest = loads.index(min(loads))
        shards[lightest].append(path)
        loads[lightest] += weight
    return [sorted(shard) for shard in shards]


def read_durations(path: Path) -> dict[str, float]:
    try:
        durations = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        durations = None
        problem = str(error)
    else:
        problem = "not a JSON object"
    if isinstance(durations, dict):
        return durations
    print(
        f"::warning title=Shard weights::{path} is unreadable ({problem}); every test file weighs the same",
        file=sys.stderr,
    )
    return {}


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

    durations = read_durations(Path(args.durations))
    weights = weights_for(args.roots, args.ignore, durations)
    if args.only is not None:
        weights = select_units(weights, Path(args.only).read_text().split(), durations)
    shard = pack(split_units(weights, durations, args.splits), args.splits)[args.group - 1]
    sys.stdout.write("".join(f"{path}\n" for path in shard))
    return 0


if __name__ == "__main__":
    sys.exit(main())
