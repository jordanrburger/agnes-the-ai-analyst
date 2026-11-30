#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

from scripts.ci import quarantine

DESCRIPTION = (
    "Open a pull request that quarantines the tests the flakiness report proves flaky, each with its own issue, "
    "and tell the owner on the issue when a quarantine entry expired."
)
QUARANTINE_FILE = "tests/quarantine.json"
SAME_COMMIT_KINDS = frozenset({"rerun_pass", "same_commit_mixed"})
PYTEST_ID = re.compile(r"^(tests|connectors)/\S+\.py::\S")
BRANCH_PREFIX = "bot/quarantine/"
ISSUE_TITLE = "Flaky test: {test}"
EXPIRED_MARKER = "<!-- quarantine-expired {test} {expires} -->"
MAX_RUNS_LISTED = 10


@dataclass(frozen=True)
class Proven:
    test: str
    score: float
    runs: int
    run_ids: list[str]
    reason: str
    added: str
    expires: str


def same_commit_runs(evidence: Iterable[dict]) -> list[str]:
    return sorted({str(item["run_id"]) for item in evidence if item.get("kind") in SAME_COMMIT_KINDS})


def proven_flaky(report: dict, listed: Iterable[str], min_events: int) -> list[Proven]:
    suggested = {entry["test"]: entry for entry in report.get("suggested_quarantine", [])}
    found = []
    for item in report.get("top", []):
        test = item["test_id"]
        runs = same_commit_runs(item.get("evidence", []))
        entry = suggested.get(test)
        if entry is None or not PYTEST_ID.match(test) or len(runs) < min_events:
            continue
        if any(test == prefix or test.startswith((prefix + "::", prefix + "[")) for prefix in listed):
            continue
        found.append(Proven(test, item["score"], item["runs"], runs, entry["reason"], entry["added"], entry["expires"]))
    return found


def add_entries(data: dict, entries: list[dict]) -> dict:
    known = {entry["test"] for entry in data["entries"]}
    return {**data, "entries": [*data["entries"], *(entry for entry in entries if entry["test"] not in known)]}


def expired(entries: Iterable[quarantine.Entry], today: date) -> list[quarantine.Entry]:
    return [entry for entry in entries if entry.expired(today)]


def issue_number(issue: str) -> int | None:
    match = re.search(r"(?:#|/issues/)(\d+)\s*$", issue.strip())
    return int(match.group(1)) if match else None


def run_link(repo: str, run_id: str) -> str:
    return f"https://github.com/{repo}/actions/runs/{run_id}"


def issue_body(repo: str, item: Proven, owner: str) -> str:
    runs = "\n".join(f"- {run_link(repo, run_id)}" for run_id in item.run_ids[:MAX_RUNS_LISTED])
    return "\n".join(
        [
            f"`{item.test}` failed and passed on the same commit in {len(item.run_ids)} runs "
            f"(flakiness score {item.score:.3f} over {item.runs} runs):",
            "",
            runs,
            "",
            f"The quarantine pull request that links this issue keeps it running without gating until {item.expires}. "
            "Fix it with the `agnes-flaky-tests` skill; the fix removes the entry from "
            f"`{QUARANTINE_FILE}` and closes this issue.",
            "",
            f"Owner: @{owner}",
        ]
    )


def expired_comment(entry: quarantine.Entry) -> str:
    return "\n".join(
        [
            EXPIRED_MARKER.format(test=entry.test, expires=entry.expires),
            f"@{entry.owner} the quarantine of `{entry.test}` expired on {entry.expires}: the test gates pull "
            "requests and the merge queue again.",
            "",
            f"Fix it and remove the entry, delete the test, or renew the entry in `{QUARANTINE_FILE}` with a new "
            "reason and expiry.",
        ]
    )


def pr_body(items: list[Proven], issues: dict[str, int]) -> str:
    lines = [
        f"Quarantines {len(items)} test(s) that failed and passed on the same commit in at least two CI runs "
        "of the last flakiness report:",
        "",
    ]
    lines += [f"- `{item.test}` (score {item.score:.3f}), #{issues[item.test]}" for item in items]
    lines += [
        "",
        "Opened by `.github/workflows/quarantine-update.yml`. Merging it stops these tests from ejecting merge-queue "
        "entries until their entries expire; each linked issue tracks the fix.",
    ]
    return "\n".join(lines)


def _gh(*args: str, stdin: str | None = None) -> str:
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True, input=stdin).stdout


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], cwd=REPO_ROOT, check=True, capture_output=True, text=True).stdout


def open_bot_pr(repo: str) -> str | None:
    prs = json.loads(_gh("pr", "list", "--repo", repo, "--state", "open", "--json", "number,headRefName"))
    return next((f"#{pr['number']}" for pr in prs if pr["headRefName"].startswith(BRANCH_PREFIX)), None)


def find_or_open_issue(repo: str, item: Proven, owner: str, dry_run: bool) -> int:
    title = ISSUE_TITLE.format(test=item.test)
    found = json.loads(
        _gh(
            "issue",
            "list",
            "--repo",
            repo,
            "--state",
            "open",
            "--search",
            f"in:title {json.dumps(title)}",
            "--json",
            "number,title",
        )
    )
    for issue in found:
        if issue["title"] == title:
            return int(issue["number"])
    if dry_run:
        print(f"[dry-run] would open issue {title!r}")
        return 0
    url = _gh(
        "issue",
        "create",
        "--repo",
        repo,
        "--title",
        title,
        "--assignee",
        owner,
        "--body-file",
        "-",
        stdin=issue_body(repo, item, owner),
    ).strip()
    number = issue_number(url)
    if number is None:
        raise RuntimeError(f"could not read the issue number from {url!r}")
    return number


def quarantine_pr(repo: str, path: Path, items: list[Proven], owner: str, today: date, dry_run: bool) -> None:
    blocking = open_bot_pr(repo)
    if blocking:
        print(f"a quarantine pull request is already open ({blocking}); the next run adds the rest")
        return
    issues = {item.test: find_or_open_issue(repo, item, owner, dry_run) for item in items}
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = [
        {
            "test": item.test,
            "reason": item.reason,
            "added": item.added,
            "expires": item.expires,
            "issue": f"#{issues[item.test]}",
        }
        for item in items
    ]
    path.write_text(json.dumps(add_entries(data, entries), indent=2) + "\n", encoding="utf-8")
    if dry_run:
        print(f"[dry-run] would open a pull request with:\n{path.read_text(encoding='utf-8')}")
        return
    branch = f"{BRANCH_PREFIX}{today.isoformat()}"
    _git("checkout", "-B", branch)
    _git("add", str(path.relative_to(REPO_ROOT)))
    _git("commit", "-m", f"ci(quarantine): quarantine {len(items)} proven flaky test(s)")
    _git("push", "--force", "origin", f"HEAD:refs/heads/{branch}")
    url = _gh(
        "pr",
        "create",
        "--repo",
        repo,
        "--base",
        "main",
        "--head",
        branch,
        "--title",
        f"ci(quarantine): quarantine {len(items)} proven flaky test(s)",
        "--reviewer",
        owner,
        "--assignee",
        owner,
        "--body-file",
        "-",
        stdin=pr_body(items, issues),
    ).strip()
    print(f"opened {url}")


def escalate_expired(repo: str, entries: list[quarantine.Entry], dry_run: bool) -> None:
    for entry in entries:
        number = issue_number(entry.issue)
        if number is None:
            print(
                f"::warning::{entry.test}: expired on {entry.expires}, and its issue {entry.issue!r} is not a GitHub issue"
            )
            continue
        marker = EXPIRED_MARKER.format(test=entry.test, expires=entry.expires)
        comments = json.loads(
            _gh("issue", "view", str(number), "--repo", repo, "--json", "comments", "--jq", "[.comments[].body]")
        )
        if any(marker in body for body in comments):
            continue
        print(f"::warning::{entry.test}: quarantine expired on {entry.expires}, telling @{entry.owner} on #{number}")
        if not dry_run:
            _gh("issue", "comment", str(number), "--repo", repo, "--body-file", "-", stdin=expired_comment(entry))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    parser.add_argument("--repo", required=True)
    parser.add_argument(
        "--report", type=Path, required=True, help="flakiness-report.json of scripts/ci/flakiness_score.py"
    )
    parser.add_argument("--quarantine", type=Path, default=REPO_ROOT / QUARANTINE_FILE)
    parser.add_argument("--min-events", type=int, required=True, help="same-commit flaky runs a test needs")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    today = datetime.now(UTC).date()
    entries = quarantine.load(args.quarantine)
    owner = json.loads(args.quarantine.read_text(encoding="utf-8"))["default_owner"]
    escalate_expired(args.repo, expired(entries, today), args.dry_run)
    report = json.loads(args.report.read_text(encoding="utf-8")) if args.report.is_file() else {}
    items = proven_flaky(report, [entry.test for entry in entries], args.min_events)
    print(f"{len(items)} proven flaky test(s) to quarantine")
    if items:
        quarantine_pr(args.repo, args.quarantine, items, owner, today, args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
