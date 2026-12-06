#!/usr/bin/env python3
"""Build per-test weights from the junit reports of green merge-queue runs.

- `build --runs DIR` reads one sub-directory per run, named by its run id, each
  holding the `ci-results-test-*` artifacts (`<artifact>/junit.xml`) of that run.
- A run is full when it holds `--reports` reports (when given) and they name
  tests of at least `--min-file-share` of the test files in the tree, so a run
  with a missing shard report or of a selected part of the suite is left out.
  The newest `--max-runs` full runs are used; with none nothing is written and
  the exit code is 3.
- The result holds the tests the newest full run collected, so a renamed or
  removed test drops out. A test's weight is the median of its time over the
  full runs it passed in at the first attempt: a test reported more than once in
  a run was rerun there, and that run gives it no sample. A test without a
  sample (skipped, failed, rerun) keeps its `--previous` weight, or gets none.
- `check FILE` exits 1 unless FILE is a non-empty mapping of test ids to finite,
  non-negative seconds.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from scripts.ci.shard_files import ID_SEPARATOR, discover

ROOTS = ["tests", "connectors"]
REPORT_GLOB = "*/junit.xml"
NOT_PASSED = ("skipped", "failure", "error")
MIN_FILE_SHARE = 0.9
MAX_RUNS = 3
NO_FULL_RUN = 3
PRECISION = 4


@dataclass
class Run:
    name: str
    reports: int = 0
    collected: set[str] = field(default_factory=set)
    passed: dict[str, float] = field(default_factory=dict)

    def files(self) -> set[str]:
        return {node.split(ID_SEPARATOR, 1)[0] for node in self.collected}


def node_id(classname: str, name: str, files: set[str]) -> str | None:
    parts = classname.split(".")
    for cut in range(len(parts), 0, -1):
        path = "/".join(parts[:cut]) + ".py"
        if path in files:
            return ID_SEPARATOR.join([path, *parts[cut:], name])
    return None


def read_run(run_dir: Path, files: set[str]) -> Run:
    run = Run(run_dir.name)
    attempts: Counter[str] = Counter()
    for report in sorted(run_dir.glob(REPORT_GLOB)):
        run.reports += 1
        for case in ET.parse(report).iter("testcase"):
            node = node_id(case.get("classname", ""), case.get("name", ""), files)
            if node is None:
                continue
            run.collected.add(node)
            attempts[node] += 1
            if any(case.find(tag) is not None for tag in NOT_PASSED):
                continue
            run.passed[node] = float(case.get("time") or 0)
    for node, count in attempts.items():
        if count > 1:
            run.passed.pop(node, None)
    return run


def run_order(run_dir: Path) -> tuple[int, str]:
    return (int(run_dir.name) if run_dir.name.isdigit() else -1, run_dir.name)


def read_runs(runs_dir: Path, files: set[str]) -> list[Run]:
    runs = []
    for run_dir in sorted((p for p in runs_dir.iterdir() if p.is_dir()), key=run_order, reverse=True):
        try:
            runs.append(read_run(run_dir, files))
        except (ET.ParseError, OSError, ValueError) as error:
            print(f"run {run_dir.name} left out: {error}", file=sys.stderr)
    return runs


def file_share(run: Run, files: set[str]) -> float:
    return len(run.files() & files) / len(files) if files else 0.0


def is_full(run: Run, files: set[str], reports: int | None, min_file_share: float) -> bool:
    if reports is not None and run.reports != reports:
        return False
    return file_share(run, files) >= min_file_share


def build(runs: list[Run], previous: dict[str, float]) -> dict[str, float]:
    weights: dict[str, float] = {}
    for node in sorted(runs[0].collected):
        times = [run.passed[node] for run in runs if node in run.passed]
        if times:
            weights[node] = round(statistics.median(times), PRECISION)
        elif node in previous:
            weights[node] = previous[node]
    return weights


def problems(weights: object) -> str | None:
    if not isinstance(weights, dict) or not weights:
        return "not a non-empty mapping"
    for node, seconds in weights.items():
        if not isinstance(node, str) or ID_SEPARATOR not in node:
            return f"{node!r} is not a test id"
        if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
            return f"{node} has a weight that is not a number"
        if not math.isfinite(seconds) or seconds < 0:
            return f"{node} has a weight that is not finite and non-negative"
    return None


def load(path: Path) -> dict[str, float]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return data if problems(data) is None else {}


def build_command(args: argparse.Namespace) -> int:
    files = set(discover(ROOTS, [], args.tree))
    runs = read_runs(args.runs, files)
    full = [run for run in runs if is_full(run, files, args.reports, args.min_file_share)][: args.max_runs]
    stats: dict[str, object] = {
        "test_files": len(files),
        "runs": {run.name: {"reports": run.reports, "file_share": round(file_share(run, files), 4)} for run in runs},
        "full_runs": [run.name for run in full],
    }
    if not full:
        print(json.dumps(stats, indent=1))
        print("no full run among the reports; nothing written", file=sys.stderr)
        return NO_FULL_RUN
    previous = load(args.previous)
    weights = build(full, previous)
    measured = {node for run in full for node in run.passed} & set(weights)
    args.out.write_text(json.dumps(weights, sort_keys=True, indent=4) + "\n")
    stats.update(
        entries=len(weights),
        measured=len(measured),
        kept_from_previous=len(weights) - len(measured),
        collected_without_weight=len(full[0].collected) - len(weights),
        seconds=round(sum(weights.values())),
        files_with_weight=len({node.split(ID_SEPARATOR, 1)[0] for node in weights}),
    )
    print(json.dumps(stats, indent=1))
    return 0


def check_command(args: argparse.Namespace) -> int:
    try:
        data = json.loads(args.file.read_text())
    except (OSError, ValueError) as error:
        print(f"{args.file}: {error}", file=sys.stderr)
        return 1
    problem = problems(data)
    if problem is not None:
        print(f"{args.file}: {problem}", file=sys.stderr)
        return 1
    print(f"{args.file}: {len(data)} weights, {sum(data.values()):.0f} s")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    build_parser = commands.add_parser("build")
    build_parser.add_argument("--runs", type=Path, required=True)
    build_parser.add_argument("--tree", type=Path, default=Path())
    build_parser.add_argument("--previous", type=Path, default=Path(".test_durations"))
    build_parser.add_argument("--out", type=Path, required=True)
    build_parser.add_argument("--reports", type=int)
    build_parser.add_argument("--min-file-share", type=float, default=MIN_FILE_SHARE)
    build_parser.add_argument("--max-runs", type=int, default=MAX_RUNS)
    build_parser.set_defaults(run=build_command)
    check_parser = commands.add_parser("check")
    check_parser.add_argument("file", type=Path)
    check_parser.set_defaults(run=check_command)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
