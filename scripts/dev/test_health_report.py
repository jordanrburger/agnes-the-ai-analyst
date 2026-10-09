#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import statistics
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

TEST_PATH = re.compile(r"^(tests/|connectors/.+/tests/)")
TEST_FILE = re.compile(r"(^|/)test_[^/]*\.py$")
TEST_DEF = re.compile(r"^\s*(async\s+)?def\s+test_")
PR_NUMBER = re.compile(r"#(\d+)")
DURATIONS_FILE = ".test_durations"
RATCHET_FILE = "tests/test_value_ratchet_frozen.json"
TOP_PR_COUNT = 5
P90 = 0.9
CI_EVENT = "merge_group"
CI_PAGE_SIZE = 100
CI_CHUNK = timedelta(days=1)
CI_WORKFLOW_PATH = ".github/workflows/ci.yml"
DIFF_FLAGS = ("--no-color", "--no-ext-diff", "--find-renames", "--src-prefix=a/", "--dst-prefix=b/")


class ReportError(Exception):
    pass


def run_git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        raise ReportError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def resolve_commit(repo: Path, rev: str) -> str | None:
    result = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def commit_time(repo: Path, rev: str) -> int:
    return int(run_git(repo, "log", "-1", "--format=%ct", rev, "--").strip())


def resolve_window(repo: Path, since: str, until: str) -> dict[str, Any]:
    end_rev = resolve_commit(repo, until)
    if end_rev is None:
        raise ReportError(f"--until {until!r} is not a commit")
    start_rev = resolve_commit(repo, since)
    if start_rev is not None:
        start_epoch = commit_time(repo, start_rev)
    else:
        parsed = run_git(repo, "rev-parse", f"--since={since}").strip()
        if not parsed.startswith("--max-age="):
            raise ReportError(f"--since {since!r} is neither a commit nor a date git understands")
        start_epoch = int(parsed.removeprefix("--max-age="))
        start_rev = (
            run_git(repo, "rev-list", "-1", "--first-parent", f"--before={start_epoch}", end_rev).strip() or None
        )
    return {
        "since": since,
        "until": until,
        "start_rev": start_rev,
        "end_rev": end_rev,
        "start_epoch": start_epoch,
        "end_epoch": commit_time(repo, end_rev),
    }


def merge_commits(repo: Path, start_rev: str | None, end_rev: str) -> list[tuple[str, str, str]]:
    rev_range = f"{start_rev}..{end_rev}" if start_rev else end_rev
    out = run_git(repo, "log", "--first-parent", "--merges", "--reverse", "--format=%H%x00%P%x00%s", rev_range, "--")
    merges = []
    for line in out.splitlines():
        sha, parents, subject = line.split("\x00", 2)
        merges.append((sha, parents.split()[0], subject))
    return merges


def is_test_path(path: str) -> bool:
    return bool(TEST_PATH.match(path)) and path.endswith(".py")


def count_test_defs(diff: str) -> tuple[int, int]:
    added = removed = 0
    path = ""
    in_hunk = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
            path = ""
        elif not in_hunk and line.startswith("--- a/"):
            path = line.removeprefix("--- a/")
        elif not in_hunk and line.startswith("+++ b/"):
            path = line.removeprefix("+++ b/")
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and is_test_path(path):
            if line.startswith("+") and TEST_DEF.match(line[1:]):
                added += 1
            elif line.startswith("-") and TEST_DEF.match(line[1:]):
                removed += 1
    return added, removed


def pr_stats(repo: Path, sha: str, parent: str, subject: str) -> dict[str, Any]:
    diff = run_git(repo, "diff", "--unified=0", *DIFF_FLAGS, parent, sha, "--", "tests", "connectors")
    added, removed = count_test_defs(diff)
    status = run_git(
        repo, "diff", "--name-only", "--diff-filter=A", *DIFF_FLAGS, parent, sha, "--", "tests", "connectors"
    )
    new_files = sorted(p for p in status.splitlines() if is_test_path(p) and TEST_FILE.search(p))
    number = PR_NUMBER.search(subject)
    return {
        "pr": int(number.group(1)) if number else None,
        "commit": sha,
        "subject": subject,
        "tests_added": added,
        "tests_removed": removed,
        "new_test_files": new_files,
    }


def nearest_rank(values: list[int], fraction: float) -> int:
    ordered = sorted(values)
    return ordered[max(math.ceil(fraction * len(ordered)), 1) - 1]


def plain(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(value, 1)


def summarize(prs: list[dict[str, Any]]) -> dict[str, Any]:
    added = [pr["tests_added"] for pr in prs]
    top = sorted(prs, key=lambda pr: pr["tests_added"], reverse=True)[:TOP_PR_COUNT]
    return {
        "pr_count": len(prs),
        "tests_added": sum(added),
        "tests_removed": sum(pr["tests_removed"] for pr in prs),
        "median_added": plain(statistics.median(added)) if added else None,
        "p90_added": nearest_rank(added, P90) if added else None,
        "new_file_pr_share": round(sum(1 for pr in prs if pr["new_test_files"]) / len(prs), 4) if prs else None,
        "top_added": [{"pr": pr["pr"], "commit": pr["commit"], "tests_added": pr["tests_added"]} for pr in top],
    }


def show_json(repo: Path, rev: str | None, path: str) -> Any:
    if rev is None:
        return None
    result = subprocess.run(
        ["git", "-C", str(repo), "show", f"{rev}:{path}"], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        return None
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ReportError(f"{path} at {rev} is not valid JSON: {exc}") from exc


def duration_stats(data: Any) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    return {"cpu_minutes": round(sum(float(v) for v in data.values()) / 60, 1), "tests": len(data)}


def durations_section(repo: Path, start_rev: str | None, end_rev: str) -> dict[str, Any]:
    start = duration_stats(show_json(repo, start_rev, DURATIONS_FILE))
    end = duration_stats(show_json(repo, end_rev, DURATIONS_FILE))
    delta = None
    if start and end:
        delta = {
            "cpu_minutes": round(end["cpu_minutes"] - start["cpu_minutes"], 1),
            "tests": end["tests"] - start["tests"],
        }
    return {"start": start, "end": end, "delta": delta}


def ratchet_sums(data: Any) -> dict[str, int] | None:
    if not isinstance(data, dict):
        return None
    sums = {}
    for category, entries in sorted(data.items()):
        if isinstance(entries, dict):
            sums[category] = sum(v if isinstance(v, int) else len(v) for v in entries.values())
        elif isinstance(entries, list):
            sums[category] = len(entries)
    return sums


def ratchet_section(repo: Path, start_rev: str | None, end_rev: str) -> dict[str, Any] | None:
    start = ratchet_sums(show_json(repo, start_rev, RATCHET_FILE))
    end = ratchet_sums(show_json(repo, end_rev, RATCHET_FILE))
    if start is None and end is None:
        return None
    return {"start": start, "end": end}


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def fetch_ci_runs(repo: Path, start_epoch: int, end_epoch: int) -> tuple[dict[int, str], list[str]]:
    runs: dict[int, str] = {}
    notes = []
    jq = '.total_count as $t | .workflow_runs[] | "\\(.id)\\t\\(.conclusion // "")\\t\\(.path)\\t\\($t)"'
    cursor = datetime.fromtimestamp(start_epoch, UTC)
    end = datetime.fromtimestamp(end_epoch, UTC)
    while cursor < end:
        chunk_end = min(cursor + CI_CHUNK, end)
        endpoint = (
            f"repos/{{owner}}/{{repo}}/actions/runs?event={CI_EVENT}"
            f"&created={iso(cursor)}..{iso(chunk_end)}&per_page={CI_PAGE_SIZE}"
        )
        result = subprocess.run(
            ["gh", "api", "--paginate", "--jq", jq, endpoint], cwd=repo, capture_output=True, text=True, check=False
        )
        if result.returncode != 0:
            raise ReportError(f"gh api failed: {result.stderr.strip()}")
        fetched = 0
        total = 0
        for line in result.stdout.splitlines():
            run_id, conclusion, path, total_count = line.split("\t")
            if path == CI_WORKFLOW_PATH:
                runs[int(run_id)] = conclusion
            fetched += 1
            total = int(total_count)
        if fetched < total:
            notes.append(f"GitHub returned {fetched} of {total} runs created {iso(cursor)}..{iso(chunk_end)}")
        cursor = chunk_end
    return runs, notes


def summarize_runs(conclusions: list[str]) -> dict[str, Any]:
    counts: dict[str, int] = {}
    for conclusion in conclusions:
        if conclusion:
            counts[conclusion] = counts.get(conclusion, 0) + 1
    success = counts.pop("success", 0)
    failure = counts.pop("failure", 0)
    return {
        "workflow": CI_WORKFLOW_PATH,
        "runs": len(conclusions),
        "success": success,
        "failure": failure,
        "other_conclusions": dict(sorted(counts.items())),
        "in_progress": sum(1 for c in conclusions if not c),
        "failure_share": round(failure / (success + failure), 4) if success + failure else None,
    }


def ci_section(repo: Path, window: dict[str, Any], explicit_until: bool) -> tuple[dict[str, Any] | None, list[str]]:
    if shutil.which("gh") is None:
        return None, ["merge-queue outcomes skipped: `gh` is not installed"]
    end_epoch = window["end_epoch"] if explicit_until else int(datetime.now(UTC).timestamp())
    try:
        runs, notes = fetch_ci_runs(repo, window["start_epoch"], end_epoch)
    except (ReportError, ValueError, OSError) as exc:
        return None, [f"merge-queue outcomes skipped: {exc}"]
    return summarize_runs(list(runs.values())), notes


def build_report(
    repo: Path, since: str, until: str, *, with_ci: bool = False, explicit_until: bool = False
) -> dict[str, Any]:
    window = resolve_window(repo, since, until)
    prs = [pr_stats(repo, *merge) for merge in merge_commits(repo, window["start_rev"], window["end_rev"])]
    report: dict[str, Any] = {
        "window": {
            **window,
            "start_time": iso(datetime.fromtimestamp(window["start_epoch"], UTC)),
            "end_time": iso(datetime.fromtimestamp(window["end_epoch"], UTC)),
        },
        "summary": summarize(prs),
        "durations": durations_section(repo, window["start_rev"], window["end_rev"]),
        "ratchet": ratchet_section(repo, window["start_rev"], window["end_rev"]),
        "ci": None,
        "notes": [],
        "prs": prs,
    }
    if report["ratchet"] is None:
        report["notes"].append(f"{RATCHET_FILE} exists at neither end of the window")
    if with_ci:
        report["ci"], notes = ci_section(repo, window, explicit_until)
        report["notes"].extend(notes)
    return report


def fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return str(plain(value))
    return str(value)


def pct(share: float | None) -> str:
    return "n/a" if share is None else f"{plain(share * 100)}%"


def signed(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"+{fmt(value)}" if value > 0 else fmt(value)


def pr_label(pr: dict[str, Any]) -> str:
    return f"#{pr['pr']}" if pr["pr"] is not None else pr["commit"][:10]


def render_markdown(report: dict[str, Any]) -> str:
    window = report["window"]
    summary = report["summary"]
    durations = report["durations"]
    start_rev = window["start_rev"][:10] if window["start_rev"] else "root"
    lines = [
        "# Test health",
        "",
        (
            f"Window: {window['start_time']} ({start_rev}) to {window['end_time']} ({window['end_rev'][:10]}), "
            "first-parent merges."
        ),
        "",
        "## Test inflow",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Merged PRs | {summary['pr_count']} |",
        f"| Test functions added | {summary['tests_added']} |",
        f"| Test functions removed | {summary['tests_removed']} |",
        f"| Added per PR, median | {fmt(summary['median_added'])} |",
        f"| Added per PR, p90 | {fmt(summary['p90_added'])} |",
        f"| PRs creating a test file | {pct(summary['new_file_pr_share'])} |",
        "",
    ]
    if summary["top_added"]:
        lines += ["Most test functions added:", ""]
        lines += [f"- {pr_label(pr)}: {pr['tests_added']}" for pr in summary["top_added"]]
        lines.append("")
    lines += ["## Suite cost (`.test_durations`)", "", "| | Start | End | Delta |", "| --- | --- | --- | --- |"]
    for key, label in (("cpu_minutes", "CPU minutes"), ("tests", "Recorded tests")):
        start = durations["start"][key] if durations["start"] else None
        end = durations["end"][key] if durations["end"] else None
        delta = durations["delta"][key] if durations["delta"] else None
        lines.append(f"| {label} | {fmt(start)} | {fmt(end)} | {signed(delta)} |")
    lines.append("")
    ratchet = report["ratchet"]
    if ratchet:
        lines += ["## Value ratchet", "", "| Category | Start | End |", "| --- | --- | --- |"]
        categories = sorted({*(ratchet["start"] or {}), *(ratchet["end"] or {})})
        for category in categories:
            start = (ratchet["start"] or {}).get(category)
            end = (ratchet["end"] or {}).get(category)
            lines.append(f"| {category} | {fmt(start)} | {fmt(end)} |")
        lines.append("")
    ci = report["ci"]
    if ci:
        others = ", ".join(f"{name} {count}" for name, count in ci["other_conclusions"].items()) or "none"
        lines += [
            "## Merge queue",
            "",
            (
                f"`{ci['workflow']}` on `{CI_EVENT}`: {ci['runs']} runs, {ci['success']} success, "
                f"{ci['failure']} failure, other conclusions: {others}, {ci['in_progress']} in progress. "
                f"Failure share, failure / (success + failure): {pct(ci['failure_share'])}."
            ),
            "",
        ]
    if report["notes"]:
        lines += ["## Notes", ""]
        lines += [f"- {note}" for note in report["notes"]]
        lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Weekly test-health report over the first-parent merges of the current branch: test functions "
            "added and removed per merged PR (lines `def test_` / `async def test_` in tests/ and "
            "connectors/**/tests/), new test_*.py files, suite CPU minutes and recorded test count from "
            ".test_durations at both ends of the window, value-ratchet totals when "
            "tests/test_value_ratchet_frozen.json exists, and optionally merge-queue run outcomes. "
            "p90 uses the nearest-rank method."
        )
    )
    parser.add_argument("--since", default="7 days ago", help="window start: a git rev or a date (default: 7 days ago)")
    parser.add_argument("--until", default=None, help="window end: a git rev (default: HEAD)")
    parser.add_argument(
        "--with-ci",
        action="store_true",
        help="add merge_group workflow-run outcomes via `gh api` (skipped with a note when gh is missing or fails)",
    )
    parser.add_argument("--markdown", type=Path, help="write the markdown report here instead of stdout")
    parser.add_argument("--json", type=Path, help="also write the full report as JSON here")
    args = parser.parse_args(argv)
    try:
        report = build_report(
            Path.cwd(), args.since, args.until or "HEAD", with_ci=args.with_ci, explicit_until=args.until is not None
        )
    except ReportError as exc:
        print(f"test_health_report: {exc}", file=sys.stderr)
        return 2
    markdown = render_markdown(report)
    if args.markdown:
        args.markdown.write_text(markdown + "\n", encoding="utf-8")
    else:
        print(markdown)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
