#!/usr/bin/env python3
from __future__ import annotations

import argparse
import fnmatch
import json
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_SHARDS = REPO_ROOT / "tests" / "remote" / "shards.yaml"
SUITE_DIR = "tests/remote"

EXIT_OK = 0
EXIT_BAD = 1
EXIT_USAGE = 2
PYTEST_NO_TESTS_COLLECTED = 5

SHARD_KEYS = frozenset({"id", "paths", "markers", "exclusive"})


class ShardError(Exception):
    pass


@dataclass(frozen=True)
class Shard:
    id: str
    paths: tuple[str, ...]
    markers: str
    exclusive: bool

    def owns(self, file_path: str) -> bool:
        for pattern in self.paths:
            if pattern.endswith("/"):
                if file_path.startswith(pattern):
                    return True
            elif fnmatch.fnmatchcase(file_path, pattern):
                return True
        return False


def load_shards(path: Path = DEFAULT_SHARDS) -> list[Shard]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (
        OSError,
        ValueError,
        LookupError,
        ArithmeticError,
        AttributeError,
        TypeError,
        RecursionError,
        yaml.YAMLError,
    ) as exc:
        raise ShardError(f"cannot read {path}: {type(exc).__name__}") from exc
    rows = raw.get("shards") if isinstance(raw, dict) else None
    if not isinstance(rows, list) or not rows:
        raise ShardError(f"{path.name}: 'shards' must be a non-empty list")
    shards: list[Shard] = []
    for row in rows:
        if not isinstance(row, dict) or set(row) != SHARD_KEYS:
            raise ShardError(f"{path.name}: every shard needs exactly the keys {sorted(SHARD_KEYS)}")
        shard_id, paths, markers, exclusive = row["id"], row["paths"], row["markers"], row["exclusive"]
        if not isinstance(shard_id, str) or not shard_id.isalnum() or shard_id != shard_id.lower():
            raise ShardError(f"{path.name}: shard id {shard_id!r} must match [a-z0-9]+")
        if not isinstance(paths, list) or not paths or not all(isinstance(p, str) and p for p in paths):
            raise ShardError(f"{path.name}: shard {shard_id!r} needs a non-empty list of paths")
        if not isinstance(markers, str) or not markers.strip():
            raise ShardError(f"{path.name}: shard {shard_id!r} needs a marker expression")
        if not isinstance(exclusive, bool):
            raise ShardError(f"{path.name}: shard {shard_id!r}: 'exclusive' must be a boolean")
        shards.append(Shard(shard_id, tuple(paths), markers.strip(), exclusive))
    ids = [shard.id for shard in shards]
    duplicates = sorted({i for i in ids if ids.count(i) > 1})
    if duplicates:
        raise ShardError(f"{path.name}: shard id(s) declared twice: {duplicates}")
    return shards


def entries(shards: Iterable[Shard], *, exclusive: bool) -> list[dict[str, str]]:
    return [
        {"shard": shard.id, "paths": " ".join(shard.paths), "markers": shard.markers}
        for shard in shards
        if shard.exclusive is exclusive
    ]


def assign(node_ids: Iterable[str], shards: Sequence[Shard]) -> tuple[list[str], dict[str, list[str]], list[str]]:
    files = sorted({node_id.split("::", 1)[0] for node_id in node_ids})
    unassigned: list[str] = []
    multiple: dict[str, list[str]] = {}
    for file_path in files:
        owners = [shard.id for shard in shards if shard.owns(file_path)]
        if not owners:
            unassigned.append(file_path)
        elif len(owners) > 1:
            multiple[file_path] = owners
    dead = [
        f"{shard.id}: {pattern}"
        for shard in shards
        for pattern in shard.paths
        if not any(Shard(shard.id, (pattern,), shard.markers, shard.exclusive).owns(f) for f in files)
    ]
    return unassigned, multiple, dead


def collect_node_ids(root: Path = REPO_ROOT) -> list[str]:
    command = [
        sys.executable,
        "-m",
        "pytest",
        SUITE_DIR,
        "-o",
        "addopts=--strict-markers",
        "--collect-only",
        "-q",
        "-p",
        "no:xdist",
        "-p",
        "no:cacheprovider",
    ]
    result = subprocess.run(command, cwd=root, capture_output=True, text=True, check=False)
    if result.returncode == PYTEST_NO_TESTS_COLLECTED:
        return []
    if result.returncode != 0:
        raise ShardError(f"collecting {SUITE_DIR} failed (pytest exit {result.returncode})")
    return [line.strip() for line in result.stdout.splitlines() if "::" in line and not line.startswith(" ")]


def check(shards: Sequence[Shard], node_ids: Sequence[str]) -> list[str]:
    if not node_ids:
        return [f"collecting {SUITE_DIR} found no test"]
    unassigned, multiple, dead = assign(node_ids, shards)
    problems = [f"in no shard: {path}" for path in unassigned]
    problems += [f"in {len(owners)} shards ({', '.join(owners)}): {path}" for path, owners in multiple.items()]
    problems += [f"matches no collected file: {entry}" for entry in dead]
    return problems


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Read tests/remote/shards.yaml. 'matrix' prints the non-exclusive shards as a workflow matrix, "
            "'exclusive' the shards that must run alone after them, 'check' collects tests/remote and fails when "
            "a test file belongs to no shard or to two."
        )
    )
    parser.add_argument("command", choices=("matrix", "exclusive", "check"))
    parser.add_argument("--shards", type=Path, default=DEFAULT_SHARDS)
    args = parser.parse_args(argv)
    try:
        shards = load_shards(args.shards)
        if args.command == "check":
            problems = check(shards, collect_node_ids())
            for problem in problems:
                print(problem)
            return EXIT_BAD if problems else EXIT_OK
    except ShardError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    print(json.dumps({"include": entries(shards, exclusive=args.command == "exclusive")}))
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
