#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import multiprocessing
import statistics
import subprocess
import sys
import tempfile
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from scripts.ci.coverage_map import load_map, test_id
from scripts.ci.coverage_select import Repo, Selector, estimate_seconds, read_durations
from scripts.ci.selection_rules import load_rules

DEFAULT_DATASET = REPO / "tests" / "fixtures" / "selection_recall_dataset.json"

_worker: dict[str, Any] = {}


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


def has_commit(repo: Path, sha: str) -> bool:
    return git(repo, "cat-file", "-e", f"{sha}^{{commit}}").returncode == 0


def select_in(worktree: Path, base: str, head: str) -> dict[str, Any]:
    result = git(worktree, "checkout", "-q", "--detach", "-f", head)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    git(worktree, "clean", "-qfdx", "-e", "node_modules")
    selection = Selector(Repo(worktree, base, head), _worker["map"], _worker["sample_hot_scopes"]).run()
    durations = _worker["durations"]
    total = sum(durations.values())
    if selection.full:
        share = 1.0
    else:
        share = estimate_seconds(selection, durations) / total if total else 0.0
    return {
        "scope": "full" if selection.full else "targeted",
        "files": sorted(selection.files),
        "tests": sorted(selection.tests),
        "share": share,
        "reason": "; ".join(selection.full),
        "rules": selection.rules,
    }


def caught_nodes(failing_nodes: set[str], outcome: dict[str, Any]) -> set[str]:
    if outcome["scope"] == "full":
        return set(failing_nodes)
    files = set(outcome["files"])
    tests = set(outcome["tests"])
    return {node for node in failing_nodes if node.split("::", 1)[0] in files or test_id(node) in tests}


def init_worker(slots: Any, map_path: str | None, sample_hot_scopes: bool) -> None:
    _worker["path"] = Path(slots.get())
    _worker["sample_hot_scopes"] = sample_hot_scopes
    _worker["map"] = load_map(Path(map_path)) if map_path else None
    _worker["durations"] = read_durations(REPO)


def run_one(job: tuple[str, str, str]) -> dict[str, Any]:
    name, base, head = job
    return {"change": name, **select_in(_worker["path"], base, head)}


def replay(
    jobs: list[tuple[str, str, str]],
    workers: int,
    map_path: Path | None,
    progress: Callable[[int, int], None],
    sample_hot_scopes: bool = False,
) -> list[dict[str, Any]]:
    with tempfile.TemporaryDirectory(prefix="selection-recall-") as tmp:
        paths = []
        for index in range(workers):
            worktree = Path(tmp) / f"wt{index}"
            git(REPO, "worktree", "add", "--detach", "-f", str(worktree), "HEAD")
            paths.append(worktree)
        try:
            manager = multiprocessing.Manager()
            slots = manager.Queue()
            for path in paths:
                slots.put(str(path))
            initargs = (slots, str(map_path) if map_path else None, sample_hot_scopes)
            with ProcessPoolExecutor(max_workers=workers, initializer=init_worker, initargs=initargs) as pool:
                results = []
                for index, outcome in enumerate(pool.map(run_one, jobs), 1):
                    results.append(outcome)
                    progress(index, len(jobs))
            return results
        finally:
            for path in paths:
                git(REPO, "worktree", "remove", "--force", str(path))


def size_line(label: str, rows: list[dict[str, Any]]) -> str:
    if not rows:
        return f"{label}: none"
    shares = [row["share"] for row in rows]
    scopes: dict[str, int] = {}
    for row in rows:
        scopes[row["scope"]] = scopes.get(row["scope"], 0) + 1
    return (
        f"{label}: n={len(rows)} median={statistics.median(shares):.1%} p75={percentile(shares, 0.75):.1%} "
        f"p90={percentile(shares, 0.9):.1%} max={max(shares):.1%} scopes={scopes}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Replay a dataset of faulty and typical changes through coverage_select and print recall and selection size."
    )
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument(
        "--map", type=Path, help="Gzipped JSON map from coverage_map.py. Without one only the rules run."
    )
    parser.add_argument("--skip-typical", action="store_true")
    parser.add_argument(
        "--sample-hot-scopes",
        action="store_true",
        help="replay the pull-request lane, which samples the covering tests of hot scopes",
    )
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--verbose", action="store_true")
    parser.add_argument("--json", type=Path, help="write per-change results here")
    args = parser.parse_args(argv)

    if args.map is None:
        print("selection_recall: no coverage map given, evaluating the rule layer only", file=sys.stderr)

    dataset = json.loads(args.dataset.read_text())
    available = [
        change for change in dataset["changes"] if has_commit(REPO, change["base"]) and has_commit(REPO, change["head"])
    ]
    wanted_typical = [] if args.skip_typical else dataset.get("typical", [])
    typical = [
        change for change in wanted_typical if has_commit(REPO, change["base"]) and has_commit(REPO, change["head"])
    ]
    skipped = len(dataset["changes"]) + len(wanted_typical) - len(available) - len(typical)
    jobs = [(change["change"], change["base"], change["head"]) for change in [*available, *typical]]
    outcomes = replay(
        jobs,
        max(1, args.jobs),
        args.map,
        lambda done, total: print(f"\rreplayed {done}/{total}", end="", file=sys.stderr, flush=True),
        args.sample_hot_scopes,
    )
    print(file=sys.stderr)
    faulty_rows = []
    total_failing = hit_failing = 0
    for change, outcome in zip(available, outcomes[: len(available)], strict=True):
        failing = set(change["failing_nodes"])
        hits = caught_nodes(failing, outcome)
        total_failing += len(failing)
        hit_failing += len(hits)
        faulty_rows.append({**outcome, "kind": change["kind"], "caught": bool(hits)})
        if args.verbose or not hits:
            print(
                f"{'ok  ' if hits else 'MISS'} {change['change'][:44]:44} {outcome['scope']:8} "
                f"{outcome['share']:6.1%} missed={sorted(failing - hits)}"
            )
    typical_rows = outcomes[len(available) :]
    total = len(faulty_rows)
    caught = sum(row["caught"] for row in faulty_rows)
    print()
    layers = "rule layer only (no coverage map)" if args.map is None else f"rule layer and coverage map {args.map.name}"
    lane = "pull-request lane, hot scopes sampled" if args.sample_hot_scopes else "every covering test of hot scopes"
    print(f"selector: coverage_select, {layers}, {lane}, the current working tree replayed on each historical head")
    print(f"changes replayed: {total} (skipped, commit not available: {skipped})")
    for kind in ("unbiased", "escape"):
        group = [row for row in faulty_rows if row["kind"] == kind]
        if group:
            print(f"  {kind}: change-level recall {sum(row['caught'] for row in group)}/{len(group)}")
    if total:
        print(f"change-level recall: {caught}/{total} = {caught / total:.1%}")
    if total_failing:
        print(f"test-level recall: {hit_failing}/{total_failing} = {hit_failing / total_failing:.1%}")
    print(size_line("selection size, faulty changes", faulty_rows))
    print(size_line("selection size, typical changes", typical_rows))
    for label, rows in (("faulty", faulty_rows), ("typical", typical_rows)):
        targeted = [row for row in rows if row["scope"] != "full"]
        if rows and targeted:
            print(size_line(f"  {label}, without the full-suite scope", targeted))
    always = {path for path in load_rules()["always_run"] if (REPO / path).is_file()}
    durations = read_durations(REPO)
    total_seconds = sum(durations.values())
    seconds = sum(s for node, s in durations.items() if node.split("::", 1)[0] in always)
    print(
        f"always-run guards: {len(always)} files, {seconds / total_seconds if total_seconds else 0:.2%} "
        "of the recorded runtime"
    )
    if args.json:
        args.json.write_text(json.dumps([*faulty_rows, *typical_rows], indent=1))
    return 0 if total and caught == total else 1


if __name__ == "__main__":
    raise SystemExit(main())
