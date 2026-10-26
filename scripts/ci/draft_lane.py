#!/usr/bin/env python3

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from scripts.ci.ci_scope import DURATIONS, IMPACTED, MAIN_SUITE, PG_SUITE, SAMPLE, suite_groups
from scripts.dev.impacted_tests import smoke_tests

NARROWABLE = (IMPACTED, SAMPLE)


def parse(text: str) -> tuple[dict[str, str], list[str]]:
    values: dict[str, str] = {}
    notes: list[str] = []
    for line in text.splitlines():
        if line.startswith("#"):
            notes.append(line)
        elif "=" in line:
            key, _, value = line.partition("=")
            values[key] = value
    return values, notes


def narrow(repo_dir: Path, values: dict[str, str], main_shards: int, pg_shards: int) -> dict[str, str]:
    if values.get("scope") not in NARROWABLE:
        return values
    tests = smoke_tests(repo_dir)
    durations = json.loads((repo_dir / DURATIONS).read_text())
    narrowed = dict(values)
    narrowed["tests"] = " ".join(tests)
    narrowed["main_groups"] = json.dumps(
        suite_groups(repo_dir, MAIN_SUITE, tests, durations, main_shards), separators=(",", ":")
    )
    narrowed["pg_groups"] = json.dumps(
        suite_groups(repo_dir, PG_SUITE, tests, durations, pg_shards), separators=(",", ":")
    )
    narrowed["light"] = "true"
    return narrowed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Narrow a pull request CI scope to the light lane a draft runs.")
    parser.add_argument("--main-shards", type=int, required=True)
    parser.add_argument("--pg-shards", type=int, required=True)
    args = parser.parse_args(argv)
    values, notes = parse(sys.stdin.read())
    narrowed = narrow(Path.cwd(), values, args.main_shards, args.pg_shards)
    for key, value in narrowed.items():
        print(f"{key}={value}")
    for note in notes:
        print(note)
    if narrowed is not values:
        print("# draft pull request: the smoke set only; ready for review runs the full pull-request lane")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
