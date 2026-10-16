#!/usr/bin/env python3
from __future__ import annotations

import argparse
import io
import json
import subprocess
import sys
import zipfile
from collections.abc import Iterable
from pathlib import Path

from scripts.ci import mq_triage
from scripts.ci.ci_scope import MAIN_SUITE, PG_SUITE
from scripts.ci.queue_test_record import COLLECTED, DONE
from scripts.ci.shard_files import discover

DESCRIPTION = "Plan which test files a PR re-runs before it may re-enter the merge queue after failing in it."
ARTIFACT_PREFIX = "queue-tests-"
NO_RETEST = frozenset({mq_triage.CAUSED_BY_AHEAD, mq_triage.QUEUE_CONFLICT})
FAILED_ONLY = frozenset({mq_triage.INFRA_CRASH, mq_triage.FLAKY_SINGLE})
REMOVALS_READ = 20


def node_file(node_id: str) -> str:
    return node_id.split("::", 1)[0]


def unfinished_files(universe: Iterable[str], collected: Iterable[str], done: Iterable[str]) -> set[str]:
    finished = set(done)
    complete: dict[str, bool] = {}
    for node_id in collected:
        path = node_file(node_id)
        complete[path] = complete.get(path, True) and node_id in finished
    return {path for path in universe if not complete.get(path, False)}


def files_to_retest(verdict: str, failed_files: Iterable[str], unfinished: set[str] | None) -> list[str] | None:
    if verdict in NO_RETEST:
        return []
    failed = set(failed_files)
    if verdict in FAILED_ONLY:
        return sorted(failed)
    if unfinished is None:
        return None
    return sorted(failed | unfinished)


def _download(repo: str, artifact_id: int) -> bytes:
    return subprocess.run(
        ["gh", "api", f"repos/{repo}/actions/artifacts/{artifact_id}/zip"], check=True, capture_output=True
    ).stdout


def _records(gh: mq_triage.GitHub, run_ids: Iterable[int]) -> tuple[list[str], list[str]] | None:
    collected: list[str] = []
    done: list[str] = []
    found = False
    for run_id in run_ids:
        artifacts = gh.rest_lines(f"repos/{gh.repo}/actions/runs/{run_id}/artifacts?per_page=100", ".artifacts[]")
        for artifact in artifacts:
            if not artifact["name"].startswith(ARTIFACT_PREFIX) or artifact.get("expired"):
                continue
            found = True
            archive = zipfile.ZipFile(io.BytesIO(_download(gh.repo, artifact["id"])))
            for name in archive.namelist():
                lines = archive.read(name).decode("utf-8").splitlines()
                if name.endswith(COLLECTED):
                    collected.extend(lines)
                elif name.endswith(DONE):
                    done.extend(lines)
    return (collected, done) if found else None


def universe(repo: Path) -> set[str]:
    return {*discover(*MAIN_SUITE, repo), *discover(*PG_SUITE, repo)}


_LATEST_REMOVAL = """
query($owner: String!, $name: String!, $number: Int!, $removals: Int!, $before: String) {
  repository(owner: $owner, name: $name) {
    pullRequest(number: $number) {
      timelineItems(itemTypes: [REMOVED_FROM_MERGE_QUEUE_EVENT], last: $removals, before: $before) {
        pageInfo { hasPreviousPage startCursor }
        nodes { ... on RemovedFromMergeQueueEvent { reason } }
      }
    }
  }
}
"""


def latest_removal_reason(gh: mq_triage.GitHub, number: int) -> str | None:
    before: str | None = None
    while True:
        data = gh.graphql(
            _LATEST_REMOVAL, owner=gh.owner, name=gh.name, number=number, removals=REMOVALS_READ, before=before
        )
        timeline = data["repository"]["pullRequest"]["timelineItems"]
        reasons = [node["reason"].lower() for node in timeline["nodes"]]
        reason = next((r for r in reversed(reasons) if r not in mq_triage.MANUAL_REASONS), None)
        if reason is not None or not timeline["pageInfo"]["hasPreviousPage"]:
            return reason
        before = timeline["pageInfo"]["startCursor"]


def plan(gh: mq_triage.GitHub, number: int, cfg: mq_triage.Config, repo: Path) -> tuple[bool, list[str] | None, str]:
    reason = latest_removal_reason(gh, number)
    if reason not in mq_triage.CI_REASONS:
        return False, [], f"latest queue removal is {reason or 'none'}, not a CI failure"
    report = mq_triage.triage(gh, number, None, mq_triage.Identity("", frozenset()), cfg, repo)
    if report.reason not in mq_triage.CI_REASONS:
        return False, [], f"latest queue removal is {report.reason or 'none'}, not a CI failure"
    verdict = report.verdict.cls
    failed = {failure.test_file for failure in report.failures if failure.test_file}
    unfinished = None
    if verdict not in NO_RETEST | FAILED_ONLY:
        records = _records(gh, report.runs)
        if records is not None:
            unfinished = unfinished_files(universe(repo), *records)
    files = files_to_retest(verdict, failed, unfinished)
    return True, files, f"{verdict} in merge-group runs {', '.join(map(str, report.runs))}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--pr", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True, help="Write the test files to re-run here, one per line.")
    parser.add_argument("--config", type=Path, default=mq_triage.CONFIG_PATH)
    args = parser.parse_args(argv)

    ejected, files, reason = plan(mq_triage.GitHub(args.repo), args.pr, mq_triage.load_config(args.config), Path.cwd())
    args.out.write_text("".join(f"{path}\n" for path in files or []), encoding="utf-8")
    print(f"ejected={'true' if ejected else 'false'}")
    print(f"retest_full={'true' if files is None else 'false'}")
    print(f"retest_count={len(files or [])}")
    print(json.dumps({"reason": reason}), file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
