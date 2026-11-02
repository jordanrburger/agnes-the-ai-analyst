#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from scripts.ci.ci_scope import MAIN_SUITE, PG_SUITE
from scripts.ci.coverage_select import read_durations
from scripts.ci.shard_files import discover, file_weights

RULES_FILE = Path(__file__).resolve().parent / "canary_rules.json"
CANARY_FILE = Path(__file__).resolve().parent / "canary_set.json"
DEFAULT_BUDGET = 0.05
MIN_FILE_SECONDS = 0.01

Targets = list[tuple[str, set[str]]]


def sweep_files(root: Path, files: list[str], rules: dict[str, Any]) -> list[str]:
    name = re.compile(rules["whole_surface_name"])
    enumerates = re.compile("|".join(rules["enumerates"]))
    found = []
    for path in files:
        target = root / path
        if not target.is_file() or not name.search(path.rsplit("/", 1)[-1]):
            continue
        if enumerates.search(target.read_text(encoding="utf-8", errors="ignore")):
            found.append(path)
    return sorted(found)


def missed(item: dict[str, Any], missed_by: str) -> bool:
    if not missed_by:
        return item.get("full_suite_only") is True
    verdict = item.get("pr_lane", {}).get(missed_by)
    return verdict is not None and not verdict["caught"]


def has_verdict(item: dict[str, Any], missed_by: str) -> bool:
    if not missed_by:
        return item.get("full_suite_only") is not None
    return item.get("pr_lane", {}).get(missed_by) is not None


def incident_targets(incidents: list[dict[str, Any]], missed_by: str = "") -> Targets:
    targets: Targets = []
    for item in incidents:
        if item["flaky"] or item["mass"] or item["requeue_of"] or not missed(item, missed_by):
            continue
        reasons = item["flaky_reasons"]
        files = {test.split("::", 1)[0] for test in item["failing_tests"] if test not in reasons}
        if files:
            targets.append((item["incident_id"], files))
    return targets


def greedy_pick(targets: Targets, cost: dict[str, float], chosen: set[str], budget_seconds: float) -> list[str]:
    covered = {name for name, files in targets if files & chosen}
    spent = sum(cost.get(path, 0.0) for path in chosen)
    picked: list[str] = []
    while True:
        gains: dict[str, int] = defaultdict(int)
        seen: dict[str, int] = defaultdict(int)
        for name, files in targets:
            for path in files:
                seen[path] += 1
                if name not in covered:
                    gains[path] += 1
        best: tuple[float, int, str] | None = None
        for path, gain in gains.items():
            seconds = max(cost.get(path, 0.0), MIN_FILE_SECONDS)
            if path in chosen or path not in cost or spent + seconds > budget_seconds:
                continue
            key = (gain / seconds, seen[path], path)
            if best is None or key[:2] > best[:2] or (key[:2] == best[:2] and path < best[2]):
                best = key
        if best is None:
            return picked
        path = best[2]
        picked.append(path)
        chosen = chosen | {path}
        spent += max(cost[path], MIN_FILE_SECONDS)
        covered |= {name for name, files in targets if path in files}


def build(
    incidents: list[dict[str, Any]],
    durations: dict[str, float],
    existing: set[str],
    rules: dict[str, Any],
    budget: float,
    root: Path,
    missed_by: str = "",
) -> dict[str, Any]:
    cost = file_weights(sorted(existing), durations)
    total = sum(cost.values())
    forced = sweep_files(root, sorted(cost), rules)
    forced_seconds = sum(cost[path] for path in forced)
    if forced_seconds > budget * total:
        raise ValueError(f"the whole-surface sweeps alone take {forced_seconds / total:.1%} of the suite")
    targets = incident_targets(incidents, missed_by)
    learned = greedy_pick(targets, cost, set(forced), budget * total)
    files = sorted({*forced, *learned})
    seconds = sum(cost[path] for path in files)
    return {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "budget_share": budget,
        "share": round(seconds / total, 4) if total else 0.0,
        "seconds": round(seconds, 1),
        "incidents_used": len(targets),
        "forced": forced,
        "learned": learned,
        "files": files,
    }


def recall(files: set[str], targets: Targets) -> tuple[int, int]:
    return sum(1 for _, wanted in targets if wanted & files), len(targets)


def leave_one_week_out(
    incidents: list[dict[str, Any]],
    durations: dict[str, float],
    existing: set[str],
    rules: dict[str, Any],
    budget: float,
    root: Path,
    missed_by: str = "",
) -> dict[str, Any]:
    rows = []
    caught = total = forced_caught = 0
    shares = []
    for week in sorted({item["week"] for item in incidents if item["week"]}):
        held = incident_targets([item for item in incidents if item["week"] == week], missed_by)
        canary = build(
            [item for item in incidents if item["week"] != week], durations, existing, rules, budget, root, missed_by
        )
        hit, count = recall(set(canary["files"]), held)
        forced_hit, _ = recall(set(canary["forced"]), held)
        rows.append(
            {
                "week": week,
                "held_out_incidents": count,
                "caught": hit,
                "caught_by_sweeps_alone": forced_hit,
                "share": canary["share"],
                "files": len(canary["files"]),
            }
        )
        caught += hit
        total += count
        forced_caught += forced_hit
        shares.append(canary["share"])
    return {
        "weeks": rows,
        "held_out_incidents": total,
        "caught": caught,
        "recall": round(caught / total, 4) if total else None,
        "recall_by_sweeps_alone": round(forced_caught / total, 4) if total else None,
        "mean_share": round(sum(shares) / len(shares), 4) if shares else None,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Pick the test files that catch the most real merge-queue incidents per CPU-second."
    )
    parser.add_argument("--incidents", type=Path, required=True, help="JSON written by mq_incidents.py")
    parser.add_argument("--budget", type=float, default=DEFAULT_BUDGET, help="share of the suite's recorded CPU time")
    parser.add_argument(
        "--missed-by",
        choices=("impacted", "coverage"),
        default="",
        help="only learn from incidents this PR-lane selector would have missed (needs mq_incidents.py --replay); "
        "by default, incidents none of the replayed selectors would have caught",
    )
    parser.add_argument("--repo", type=Path, default=REPO)
    parser.add_argument("--out", type=Path, default=CANARY_FILE)
    parser.add_argument("--validate", action="store_true", help="leave-one-week-out report instead of writing the set")
    args = parser.parse_args(argv)
    incidents = json.loads(args.incidents.read_text(encoding="utf-8"))["incidents"]
    rules = json.loads(RULES_FILE.read_text(encoding="utf-8"))
    if not any(has_verdict(item, args.missed_by) for item in incidents):
        lane = f"{args.missed_by} " if args.missed_by else ""
        parser.error(f"the incidents carry no {lane}PR-lane verdict; build them with mq_incidents.py --replay")
    durations = read_durations(args.repo)
    existing = {*discover(*MAIN_SUITE, args.repo), *discover(*PG_SUITE, args.repo)}
    if args.validate:
        print(
            json.dumps(
                leave_one_week_out(incidents, durations, existing, rules, args.budget, args.repo, args.missed_by),
                indent=2,
            )
        )
        return 0
    canary = build(incidents, durations, existing, rules, args.budget, args.repo, args.missed_by)
    args.out.write_text(json.dumps(canary, indent=2) + "\n", encoding="utf-8")
    print(
        f"{len(canary['files'])} files ({len(canary['forced'])} whole-surface sweeps, {len(canary['learned'])} learned), "
        f"{canary['share']:.1%} of the suite, from {canary['incidents_used']} incidents, written to {args.out}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
