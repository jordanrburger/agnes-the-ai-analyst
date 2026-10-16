#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

DEFAULT_CAP = 10
TEST_JOB = re.compile(r"^(test-shard|test-pg) \((\d+)\)$")
CLEAN = frozenset({"success", "skipped"})


def report_dir(job_name: str) -> str | None:
    matched = TEST_JOB.match(job_name)
    return f"queue-junit-{matched.group(1)}-{matched.group(2)}" if matched else None


def node_id(case: ET.Element, root: Path) -> str | None:
    parts = case.get("classname", "").split(".")
    for end in range(len(parts), 0, -1):
        relative = "/".join(parts[:end]) + ".py"
        if (root / relative).is_file():
            return "::".join([relative, *parts[end:], case.get("name", "")])
    return None


def failing_cases(junit: Path) -> list[ET.Element]:
    return [
        case
        for case in ET.parse(junit).getroot().iter("testcase")
        if case.find("failure") is not None or case.find("error") is not None
    ]


def failing_ids(junit: Path, root: Path) -> list[str] | None:
    found = [node_id(case, root) for case in failing_cases(junit)]
    ids = [test_id for test_id in found if test_id]
    if not found or len(ids) != len(found):
        return None
    return ids


def plan(
    jobs: list[dict[str, str]], junit_root: Path, repo_root: Path, base_root: Path, cap: int
) -> tuple[list[str], str]:
    ids: set[str] = set()
    for job in jobs:
        conclusion = job.get("conclusion") or ""
        directory = report_dir(job.get("name", ""))
        if directory is None or conclusion in CLEAN:
            continue
        if conclusion != "failure":
            return [], f"{job['name']} ended {conclusion or 'unfinished'}, not with failing tests"
        report = junit_root / directory / "junit.xml"
        if not report.is_file():
            return [], f"{job['name']} left no test report"
        found = failing_ids(report, repo_root)
        if found is None:
            return [], f"{job['name']} failed outside a test: a collection error, a crash or an unreadable report"
        ids.update(found)
    if not ids:
        return [], "no failing test was found in the shard reports"
    if len(ids) > cap:
        return [], f"{len(ids)} tests failed, over the {cap} the re-check covers"
    for test_id in sorted(ids):
        if not (base_root / test_id.split("::", 1)[0]).is_file():
            return [], f"{test_id} does not exist on the base commit"
    return sorted(ids), ""


def verdict(ids: list[str], base_junit: Path, base_root: Path) -> tuple[bool, str]:
    if not base_junit.is_file():
        return False, "the re-run on the base commit left no report"
    failed_on_base = {found for case in failing_cases(base_junit) if (found := node_id(case, base_root))}
    passed = [test_id for test_id in ids if test_id not in failed_on_base]
    if passed:
        return False, f"{len(passed)} of {len(ids)} failing tests pass on the base commit: {', '.join(passed[:5])}"
    return True, f"all {len(ids)} failing tests fail on the base commit too"


def _jobs(repo: str, run_id: str) -> list[dict[str, str]]:
    result = subprocess.run(
        [
            "gh",
            "api",
            "--paginate",
            f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100",
            "--jq",
            ".jobs[] | {name, conclusion}",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"gh api jobs failed: {result.stderr.strip()}")
    return [json.loads(line) for line in result.stdout.splitlines() if line.strip()]


def _plan_command(args: argparse.Namespace) -> int:
    try:
        jobs = _jobs(args.repo, args.run_id)
        ids, why = plan(jobs, Path(args.junit_dir), Path.cwd(), Path(args.base_root), args.cap)
    except (RuntimeError, ET.ParseError, OSError, ValueError) as error:
        ids, why = [], f"the base re-check could not plan: {error}"
    Path(args.out).write_text("".join(f"{test_id}\n" for test_id in ids), encoding="utf-8")
    print(f"blamed={'false' if ids else 'true'}")
    print(f"count={len(ids)}")
    print(f"why={why}")
    return 0


def _verdict_command(args: argparse.Namespace) -> int:
    ids = [line for line in Path(args.ids).read_text(encoding="utf-8").splitlines() if line]
    try:
        cleared, why = verdict(ids, Path(args.base_junit), Path(args.base_root))
    except (ET.ParseError, OSError) as error:
        cleared, why = False, f"the base report is unreadable: {error}"
    print(f"preexisting={'true' if cleared else 'false'}")
    print(f"why={why}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Re-run a merge-queue entry's failing tests on the queue's base commit."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    planner = commands.add_parser("plan")
    planner.add_argument("--repo", required=True)
    planner.add_argument("--run-id", required=True)
    planner.add_argument("--junit-dir", required=True)
    planner.add_argument("--base-root", required=True)
    planner.add_argument("--out", required=True)
    planner.add_argument("--cap", type=int, default=DEFAULT_CAP)
    planner.set_defaults(handler=_plan_command)
    judge = commands.add_parser("verdict")
    judge.add_argument("--ids", required=True)
    judge.add_argument("--base-junit", required=True)
    judge.add_argument("--base-root", required=True)
    judge.set_defaults(handler=_verdict_command)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    return args.handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
