#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import uuid
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from scripts.ci.annotate_test_failures import read_failures
from scripts.rc.slack_message import escape, link, message
from scripts.rc.slack_message import field as slack_field

DESCRIPTION = (
    "Post-merge safety net: skip a head the full suite already passed on, find the commit that broke "
    "main by bisecting only the failing tests, open a revert PR for it and tell Slack when the state of main changes."
)
REPO_ROOT = Path(__file__).resolve().parents[2]
CI_WORKFLOW = "ci.yml"
DEFAULT_OWNER = "jhvlk-keb"
QUARANTINE_FILE = "tests/quarantine.json"
STATE_ARTIFACT = "postmerge-state"
JUNIT_ARTIFACT_PREFIX = "nightly-junit-"
ADOPTABLE_BRANCH = "main"
ADOPTABLE_EVENTS = frozenset({"workflow_dispatch", "schedule"})
STATE_RED = "red"
STATE_GREEN = "green"
STATE_UNKNOWN = "unknown"
NO_CULPRIT_KEY = "none"
REVERT_BRANCH_PREFIX = "revert/"
LOOKBACK_COMMITS = 120
MAX_BISECT_TESTS = 40
MAX_REVERTS_PER_DAY = 4
SKIPPED_REVERT_LABELS = frozenset({"release-cut"})
USAGE_ERROR_EXIT_CODE = 4
NO_TESTS_EXIT_CODE = 5
BROWSER_TESTS = re.compile(r"^tests/(test_narrow_width_[a-z_]+|test_rc_ui_offenders)\.py")
_OUTCOME = re.compile(r"(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS)\b")
FAILED_CONCLUSIONS = frozenset({"failure", "timed_out"})
BASE_INSTALL = ("dev", "server", "extraction")
NIGHTLY_JOB_INSTALL = {"rich-extras": ("dev", "server", "docling", "embeddings")}
ROLLUP_JOB = "test"
ADOPT_POLL_SECONDS = 60

_TIMESTAMP = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ?")
_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_SUMMARY_START = re.compile(r"^=+ short test summary info =+$")
_SUMMARY_END = re.compile(r"^=+ .*\bin [0-9.]+s\b.*=+$")
_SUMMARY_LINE = re.compile(r"^(?:FAILED|ERROR) ((?:tests|connectors)/\S+?\.py(?:::.+?)?)(?: - .*)?$")
_NOT_FOUND = re.compile(r"not found: (\S+)")
_MERGE_SUBJECT = re.compile(r"^Merge pull request #(\d+) from ")
_MATRIX_COUNT = {"test-shard": re.compile(r'MAIN_SHARDS:\s*"(\d+)"'), "test-pg": re.compile(r'PG_SHARDS:\s*"(\d+)"')}

RunAt = Callable[[str, list[str]], set[str]]


class Inconclusive(Exception):
    pass


def quote_fields(**fields: object) -> str:
    return "\n".join(f"{key}={value}" for key, value in fields.items())


def parse_summary_failures(log: str) -> list[str]:
    found: list[str] = []
    inside = False
    for raw in log.splitlines():
        line = _ANSI.sub("", _TIMESTAMP.sub("", raw)).rstrip()
        if _SUMMARY_START.match(line):
            inside = True
            continue
        if inside and _SUMMARY_END.match(line):
            inside = False
            continue
        if not inside:
            continue
        match = _SUMMARY_LINE.match(line)
        if match and match.group(1) not in found:
            found.append(match.group(1))
    return found


def _load_quarantine(path: Path) -> dict:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def read_quarantine(path: Path, today: str) -> list[str]:
    entries = _load_quarantine(path).get("entries", [])
    return [e["test"] for e in entries if not e.get("expires") or e["expires"] >= today]


def quarantine_owner(path: Path) -> str:
    return _load_quarantine(path).get("default_owner") or DEFAULT_OWNER


def is_quarantined(node_id: str, quarantine: Iterable[str]) -> bool:
    return any(node_id == entry or node_id.startswith((entry + "::", entry + "[")) for entry in quarantine)


def split_flaky(run_at: RunAt, sha: str, tests: list[str]) -> tuple[list[str], list[str]]:
    failing = run_at(sha, tests)
    return [t for t in tests if t in failing], [t for t in tests if t not in failing]


def failing_twice(run_at: RunAt) -> RunAt:
    def probe(sha: str, tests: list[str]) -> set[str]:
        first = run_at(sha, tests)
        if not first:
            return set()
        return first & run_at(sha, [t for t in tests if t in first])

    return probe


@dataclass
class BisectStep:
    sha: str
    tests: list[str]
    failing: list[str]


@dataclass
class BisectOutcome:
    culprit_index: dict[str, int] = field(default_factory=dict)
    fails_at_good: list[str] = field(default_factory=list)
    steps: list[BisectStep] = field(default_factory=list)


def bisect_first_bad(history: Sequence[str], good: str, tests: Sequence[str], probe: RunAt) -> BisectOutcome:
    outcome = BisectOutcome()
    cache: dict[tuple[str, str], bool] = {}

    def failing_at(sha: str, wanted: list[str]) -> set[str]:
        missing = [t for t in wanted if (sha, t) not in cache]
        if missing:
            failed = probe(sha, missing)
            outcome.steps.append(BisectStep(sha, list(missing), sorted(failed)))
            for test in missing:
                cache[(sha, test)] = test in failed
        return {t for t in wanted if cache[(sha, t)]}

    outcome.fails_at_good = sorted(failing_at(good, list(tests)))
    interval = {t: [-1, len(history) - 1] for t in tests if t not in outcome.fails_at_good}
    while True:
        open_tests = [t for t, (lo, hi) in interval.items() if hi - lo > 1]
        if not open_tests:
            break
        lo, hi = interval[open_tests[0]]
        mid = (lo + hi) // 2
        probed = [t for t in open_tests if interval[t][0] < mid < interval[t][1]]
        failed = failing_at(history[mid], probed)
        for test in probed:
            if test in failed:
                interval[test][1] = mid
            else:
                interval[test][0] = mid
    outcome.culprit_index = {t: hi for t, (_, hi) in interval.items()}
    return outcome


def group_by_culprit(outcome: BisectOutcome, history: Sequence[str]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for test, index in outcome.culprit_index.items():
        grouped.setdefault(history[index], []).append(test)
    return grouped


def expected_matrix_sizes(ci_text: str) -> dict[str, int]:
    return {job: int(m.group(1)) for job, pattern in _MATRIX_COUNT.items() if (m := pattern.search(ci_text))}


def run_covers_full_suite(jobs: Iterable[dict], sizes: dict[str, int]) -> bool:
    if set(sizes) != set(_MATRIX_COUNT):
        return False
    passed = {job: 0 for job in sizes}
    for item in jobs:
        name = item.get("name", "")
        for job in sizes:
            if name.startswith(f"{job} (") and item.get("conclusion") == "success":
                passed[job] += 1
    return all(passed[job] >= sizes[job] for job in sizes)


def jobs_passed(jobs: Iterable[dict], names: Iterable[str]) -> bool:
    passed = {item.get("name") for item in jobs if item.get("conclusion") == "success"}
    return all(name in passed for name in names)


def is_test_job(name: str) -> bool:
    return name.startswith("test-") or name in NIGHTLY_JOB_INSTALL or name == ROLLUP_JOB


def nightly_jobs(names: Iterable[str]) -> list[str]:
    return sorted({name for name in names if name in NIGHTLY_JOB_INSTALL})


def lane_install(names: Iterable[str]) -> list[str]:
    nightly = nightly_jobs(names)
    if not nightly:
        return list(BASE_INSTALL)
    return list(dict.fromkeys(extra for name in nightly for extra in NIGHTLY_JOB_INSTALL[name]))


def lane_jobs(jobs: Sequence[dict]) -> list[dict]:
    nightly = nightly_jobs(job["name"] for job in jobs)
    return [job for job in jobs if job["name"] in nightly] if nightly else list(jobs)


def merge_pr_number(subject: str) -> int | None:
    match = _MERGE_SUBJECT.match(subject)
    return int(match.group(1)) if match else None


def _sh(*args: str, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd or REPO_ROOT, capture_output=True, text=True, check=check)


def _gh_json(*args: str) -> object:
    return json.loads(_sh("gh", *args).stdout or "null")


def _gh_lines(path: str, jq: str) -> list[dict]:
    out = _sh("gh", "api", "--paginate", path, "--jq", jq).stdout
    return [json.loads(line) for line in out.splitlines() if line.strip()]


def _output(fields: dict[str, object]) -> None:
    text = quote_fields(**fields)
    print(text)
    target = os.environ.get("GITHUB_OUTPUT")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(text + "\n")


class Github:
    def __init__(self, repo: str) -> None:
        self.repo = repo

    def full_suiterecorded_pass(self, sha: str, sizes: dict[str, int], also: Sequence[str] = ()) -> str | None:
        status = "completed" if also else "success"
        runs = _gh_lines(
            f"repos/{self.repo}/actions/workflows/{CI_WORKFLOW}/runs?head_sha={sha}&status={status}&per_page=30",
            ".workflow_runs[] | {id, event, html_url}",
        )
        for run in runs:
            if also and run["event"] not in ADOPTABLE_EVENTS:
                continue
            jobs = _gh_lines(f"repos/{self.repo}/actions/runs/{run['id']}/jobs?per_page=100&filter=latest", ".jobs[]")
            if run_covers_full_suite(jobs, sizes) and jobs_passed(jobs, also):
                return run["html_url"]
        return None


def read_previous_state(repo: str) -> dict:
    unknown = {"state": STATE_UNKNOWN, "reported": []}
    try:
        listing = _gh_json("api", f"repos/{repo}/actions/artifacts?name={STATE_ARTIFACT}&per_page=10") or {}
        live = [a for a in listing.get("artifacts", []) if not a.get("expired")]
        if not live:
            return unknown
        with tempfile.TemporaryDirectory() as target:
            _sh(
                "gh",
                "run",
                "download",
                str(live[0]["workflow_run"]["id"]),
                "--repo",
                repo,
                "-n",
                STATE_ARTIFACT,
                "-D",
                target,
            )
            loaded = json.loads((Path(target) / "state.json").read_text(encoding="utf-8"))
    except (subprocess.CalledProcessError, RuntimeError, OSError, KeyError, ValueError):
        return unknown
    state = loaded.get("state")
    return {
        "state": state if state in (STATE_RED, STATE_GREEN) else STATE_UNKNOWN,
        "reported": loaded.get("reported", []),
    }


def transition(previous: str, current: str) -> str | None:
    if current == STATE_RED and previous != STATE_RED:
        return "turned_red"
    if current == STATE_GREEN and previous == STATE_RED:
        return "recovered"
    return None


def reported_keys(result: dict) -> list[str]:
    return sorted({c["short"] for c in result["culprits"]}) or [NO_CULPRIT_KEY]


def should_report_bisect(previous: dict, current_keys: list[str]) -> bool:
    return sorted(previous.get("reported", [])) != sorted(current_keys)


def write_state(path: str, state: str, head: str, run_id: str, reported: list[str]) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(
        json.dumps({"state": state, "head": head, "run": run_id, "reported": reported}), encoding="utf-8"
    )


def _title(text: str, dry_run: bool) -> str:
    return f"[dry-run] {text}" if dry_run else text


def _mode_field(dry_run: bool) -> list[str]:
    return [slack_field("Mode", "dry-run: nothing was opened, this is what live mode would do")] if dry_run else []


def _head_fields(repo: str, sha: str, run_url: str, state: str, dry_run: bool) -> list[str]:
    commit = link(f"https://github.com/{repo}/commit/{sha}", sha[:10])
    return [
        slack_field("Main", state),
        slack_field("Commit", commit),
        slack_field("Run", link(run_url, "full suite run")),
        *_mode_field(dry_run),
    ]


def red_payload(repo: str, result: dict, *, colour: str, max_tests: int, dry_run: bool) -> dict:
    sha = result["bad_sha"]
    sections = []
    confirmed = result["confirmed"]
    if confirmed:
        listed = "\n".join(f"• `{escape(t)}`" for t in confirmed[:max_tests])
        if len(confirmed) > max_tests:
            listed += f"\n• and {len(confirmed) - max_tests} more"
        sections.append(slack_field(f"Failing tests, red again on a re-run ({len(confirmed)})", listed))
    if result["flaky"]:
        listed = "\n".join(f"• `{escape(t)}`" for t in result["flaky"][:max_tests])
        if len(result["flaky"]) > max_tests:
            listed += f"\n• and {len(result['flaky']) - max_tests} more"
        sections.append(slack_field(f"Flaky, passed on the re-run ({len(result['flaky'])})", listed))
    if result["unattributed_jobs"]:
        sections.append(
            slack_field("Jobs that failed without a failing test", escape(", ".join(result["unattributed_jobs"])))
        )
    if result.get("unreadable_jobs"):
        sections.append(
            slack_field("Jobs whose test results could not be read", escape(", ".join(result["unreadable_jobs"])))
        )
    if not sections:
        sections.append(slack_field("Failing tests", "none could be read from the logs. Read the run."))
    return message(
        _title(f"main turned red ({sha[:10]})", dry_run),
        sections,
        colour=colour,
        fields=_head_fields(repo, sha, result["run_url"], "red", dry_run),
    )


def bisect_payload(repo: str, result: dict, outcomes: dict[str, str], *, colour: str, dry_run: bool) -> dict:
    sha = result["bad_sha"]
    sections = []
    for culprit in result["culprits"]:
        commit = link(f"https://github.com/{repo}/commit/{culprit['sha']}", culprit["short"])
        pr_number = culprit["pr"]
        pull = f" {link(f'https://github.com/{repo}/pull/{pr_number}', f'#{pr_number}')}" if pr_number else ""
        outcome = outcomes.get(culprit["short"], "")
        outcome_text = link(outcome, "revert PR") if outcome.startswith("https://") else escape(outcome)
        tests = "\n".join(f"• `{escape(t)}`" for t in culprit["tests"][:10])
        sections.append(
            slack_field(
                "Culprit",
                f"{commit}{pull}: {escape(culprit['subject'])}\nBisected over {culprit['range']} commits\n"
                f"Revert: {outcome_text}\n{tests}",
            )
        )
    reasons = [escape(item["test"]) + ": " + escape(item["reason"]) for item in result["unresolved"]]
    if result["note"]:
        reasons.insert(0, escape(result["note"]))
    if not result["culprits"] and not reasons:
        reasons.append("no failing test stayed red on the re-run, so there is nothing to bisect")
    if reasons and not result["culprits"]:
        sections.append(slack_field("No revert PR opened", "\n".join(f"• {r}" for r in reasons)))
    elif reasons:
        sections.append(slack_field("Also", "\n".join(f"• {r}" for r in reasons)))
    return message(
        _title(f"main bisect result ({sha[:10]})", dry_run),
        sections,
        colour=colour,
        fields=_head_fields(repo, sha, result["run_url"], "red", dry_run),
    )


def green_payload(repo: str, sha: str, run_url: str, *, colour: str, dry_run: bool) -> dict:
    return message(
        _title(f"main is green again ({sha[:10]})", dry_run),
        [],
        colour=colour,
        fields=_head_fields(repo, sha, run_url, "green again", dry_run),
    )


def write_payloads(directory: str, payloads: list[dict]) -> None:
    target = Path(directory)
    target.mkdir(parents=True, exist_ok=True)
    for index, payload in enumerate(payloads, start=1):
        (target / f"slack-{index}.json").write_text(json.dumps(payload), encoding="utf-8")


def cmd_resolve(args: argparse.Namespace) -> int:
    sizes = expected_matrix_sizes((REPO_ROOT / ".github/workflows" / CI_WORKFLOW).read_text(encoding="utf-8"))
    sha = _sh("git", "rev-parse", "HEAD").stdout.strip()
    green_run = Github(args.repo).full_suiterecorded_pass(sha, sizes)
    previous = read_previous_state(args.repo)
    _output(
        {
            "sha": sha,
            "already_green": "true" if green_run else "false",
            "green_run": green_run or "",
            "previous_state": previous["state"],
            "previous_reported": json.dumps(previous["reported"]),
        }
    )
    return 0


def without_redundant_rollup(jobs: Sequence[dict]) -> list[dict]:
    others = [job for job in jobs if job["name"] != ROLLUP_JOB]
    return others or list(jobs)


def failed_jobs(repo: str, run_id: int) -> list[dict]:
    jobs = _gh_lines(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100&filter=latest", ".jobs[]")
    return without_redundant_rollup(
        [j for j in jobs if j.get("conclusion") in FAILED_CONCLUSIONS and is_test_job(j["name"])]
    )


def junit_artifact_name(job_name: str) -> str:
    return JUNIT_ARTIFACT_PREFIX + re.sub(r"[^a-z0-9]+", "-", job_name.lower()).strip("-")


def _warn(text: str) -> None:
    print(f"::warning::{text}")


def _detail(proc: subprocess.CompletedProcess[str]) -> str:
    return (proc.stderr or proc.stdout or "").strip().replace("\n", " ")[:500] or "no output"


def download_junit_reports(repo: str, run_id: int, target: Path) -> None:
    proc = _sh(
        "gh",
        "run",
        "download",
        str(run_id),
        "--repo",
        repo,
        "--pattern",
        f"{JUNIT_ARTIFACT_PREFIX}*",
        "--dir",
        str(target),
        check=False,
    )
    if proc.returncode != 0:
        _warn(f"could not download the JUnit reports of run {run_id} (exit {proc.returncode}): {_detail(proc)}")


def junit_failures(report_dir: Path) -> list[str] | None:
    reports = sorted(report_dir.glob("*.xml")) if report_dir.is_dir() else []
    if not reports:
        return None
    found: list[str] = []
    for report in reports:
        try:
            failures = read_failures(report)
        except ET.ParseError as error:
            _warn(f"unreadable JUnit report {report}: {error}")
            return None
        found.extend(f.test_id for f in failures if f.test_id not in found)
    return found


def log_failures(repo: str, job: dict) -> list[str] | None:
    proc = _sh("gh", "api", f"repos/{repo}/actions/jobs/{job['id']}/logs", check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        _warn(f"could not read the log of {job['name']} (exit {proc.returncode}): {_detail(proc)}")
        return None
    return parse_summary_failures(proc.stdout)


def collect_failures(repo: str, run_id: int, jobs: Sequence[dict]) -> tuple[list[str], list[str], list[str]]:
    tests: list[str] = []
    unattributed: list[str] = []
    unreadable: list[str] = []
    with tempfile.TemporaryDirectory(prefix="postmerge-junit-") as tmp:
        if jobs:
            download_junit_reports(repo, run_id, Path(tmp))
        for job in jobs:
            found = junit_failures(Path(tmp) / junit_artifact_name(job["name"]))
            if found is None:
                found = log_failures(repo, job)
            if found is None:
                unreadable.append(job["name"])
                continue
            if not found:
                unattributed.append(job["name"])
            tests.extend(t for t in found if t not in tests)
    return tests, unattributed, unreadable


def lock_hash() -> str:
    lock = REPO_ROOT / "uv.lock"
    return hashlib.sha256(lock.read_bytes()).hexdigest() if lock.exists() else ""


def pytest_runner(
    extra_args: Sequence[str], installed_hash: str | None = None, install: Sequence[str] = BASE_INSTALL
) -> RunAt:
    installed_lock = {"hash": installed_hash}

    def ensure_deps() -> None:
        current = lock_hash()
        if installed_lock["hash"] not in (None, current):
            subprocess.run(
                ["scripts/ci/install-from-lock.sh", *install],
                cwd=REPO_ROOT,
                env={**os.environ, "INSTALL_PYTHON": sys.executable},
                check=True,
            )
        installed_lock["hash"] = current

    def run_at(sha: str, tests: list[str]) -> set[str]:
        _sh("git", "checkout", "--detach", "--force", sha)
        ensure_deps()
        remaining = [t for t in tests if (REPO_ROOT / t.split("::", 1)[0]).exists()]
        failed: set[str] = set()
        env = {**os.environ, "TESTING": "1"}
        if any(BROWSER_TESTS.match(t) for t in remaining):
            subprocess.run(
                [sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"], cwd=REPO_ROOT, check=True
            )
            env["AGNES_REQUIRE_BROWSER"] = "1"
        while remaining:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "pytest",
                    *remaining,
                    "-rfE",
                    "--tb=line",
                    "-v",
                    "-p",
                    "no:cacheprovider",
                    *extra_args,
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                env=env,
                check=False,
            )
            output = _ANSI.sub("", proc.stdout + proc.stderr)
            if proc.returncode == NO_TESTS_EXIT_CODE:
                break
            if proc.returncode == USAGE_ERROR_EXIT_CODE:
                absent = {m.group(1) for m in _NOT_FOUND.finditer(output)}
                gone = [t for t in remaining if any(a == t or a.endswith(t) or t.startswith(a) for a in absent)]
                if not gone:
                    raise Inconclusive(f"pytest usage error at {sha[:8]}: {output.strip()[-300:]}")
                remaining = [t for t in remaining if t not in gone]
                continue
            reported = set(parse_summary_failures_lines(output))
            failed |= {t for t in remaining if t in reported}
            unproven = [t for t in remaining if t not in failed and "::" in t and not recorded_pass(output, t)]
            if unproven:
                raise Inconclusive(f"no pass or fail recorded at {sha[:8]} for: {', '.join(unproven[:5])}")
            if proc.returncode != 0 and not failed:
                failed |= set(remaining)
            break
        return failed

    return run_at


def recorded_pass(output: str, test_id: str) -> bool:
    exact = re.compile(r"(?<!\S)" + re.escape(test_id) + r"(?!\S)")
    for line in output.splitlines():
        found = exact.search(line)
        if found:
            match = _OUTCOME.search(line[: found.start()] + " " + line[found.end() :])
            if match and match.group(1) in ("PASSED", "XPASS", "XFAIL"):
                return True
    return False


def parse_summary_failures_lines(output: str) -> list[str]:
    found = []
    for raw in output.splitlines():
        match = _SUMMARY_LINE.match(_ANSI.sub("", raw).rstrip())
        if match:
            found.append(match.group(1))
    return found


def first_parent_history(good: str, bad: str) -> list[str]:
    return _sh("git", "rev-list", "--first-parent", "--reverse", f"{good}..{bad}").stdout.split()


def find_last_good(gh: Github, bad: str, sizes: dict[str, int], lookback: int, also: Sequence[str] = ()) -> str | None:
    older = _sh("git", "rev-list", "--first-parent", f"--max-count={lookback + 1}", bad).stdout.split()[1:]
    for sha in older:
        if gh.full_suiterecorded_pass(sha, sizes, also):
            return sha
    return None


def describe_commit(sha: str) -> dict:
    subject = _sh("git", "show", "-s", "--format=%s", sha).stdout.strip()
    parents = _sh("git", "show", "-s", "--format=%P", sha).stdout.split()
    return {"sha": sha, "short": sha[:8], "subject": subject, "pr": merge_pr_number(subject), "merge": len(parents) > 1}


def empty_result(bad: str, run_url: str) -> dict[str, object]:
    return {
        "bad_sha": bad,
        "run_url": run_url,
        "good_sha": None,
        "failed": [],
        "unattributed_jobs": [],
        "unreadable_jobs": [],
        "quarantined": [],
        "flaky": [],
        "confirmed": [],
        "culprits": [],
        "unresolved": [],
        "note": "",
    }


def cmd_triage(args: argparse.Namespace) -> int:
    gh = Github(args.repo)
    sizes = expected_matrix_sizes((REPO_ROOT / ".github/workflows" / CI_WORKFLOW).read_text(encoding="utf-8"))
    quarantine = read_quarantine(REPO_ROOT / args.quarantine, _today())
    result = empty_result(args.bad, f"https://github.com/{args.repo}/actions/runs/{args.run_id}")
    result["run_id"] = args.run_id
    installed_hash = lock_hash()
    _sh("git", "checkout", "--detach", "--force", args.bad)
    jobs = failed_jobs(args.repo, args.run_id)
    lane = lane_jobs(jobs)
    nightly = nightly_jobs(job["name"] for job in lane)
    result["nightly_jobs"] = nightly
    result["left_to_hourly_net"] = [job["name"] for job in jobs if job not in lane]
    failed, unattributed, unreadable = collect_failures(args.repo, args.run_id, lane)
    result["failed"] = failed
    result["unattributed_jobs"] = unattributed
    result["unreadable_jobs"] = unreadable
    candidates = [t for t in failed if not is_quarantined(t, quarantine)]
    if not failed and (unattributed or unreadable):
        result["note"] = (
            f"no test to re-run: {', '.join(unattributed + unreadable)} failed without a readable failing test; "
            "read the run"
        )
    result["quarantined"] = [t for t in failed if t not in candidates]
    run_at = pytest_runner(
        ["-n", "logical"] if len(candidates) > 8 else [], installed_hash, lane_install(job["name"] for job in lane)
    )
    confirmed: list[str] = []
    try:
        if candidates:
            confirmed, flaky = split_flaky(run_at, args.bad, candidates)
            result["confirmed"], result["flaky"] = confirmed, flaky
        if len(confirmed) > MAX_BISECT_TESTS:
            result["note"] = (
                f"{len(confirmed)} failing tests is past the bisect cap of {MAX_BISECT_TESTS}; looks like an infrastructure or environment break, not one commit"
            )
            confirmed = []
        if confirmed:
            good = find_last_good(gh, args.bad, sizes, args.lookback, nightly)
            result["good_sha"] = good
            if good is None:
                wanted = f"a full green run{' with ' + ', '.join(nightly) + ' green' if nightly else ''}"
                result["note"] = f"no commit with {wanted} in the {args.lookback} commits before {args.bad[:8]}"
            else:
                history = first_parent_history(good, args.bad)
                outcome = bisect_first_bad(history, good, confirmed, failing_twice(run_at))
                result["unresolved"] = [
                    {"test": t, "reason": "fails on the last good commit too, so no commit in the range caused it"}
                    for t in outcome.fails_at_good
                ]
                result["culprits"] = [
                    {**describe_commit(sha), "tests": tests, "range": len(history)}
                    for sha, tests in group_by_culprit(outcome, history).items()
                ]
                result["steps"] = [asdict(s) for s in outcome.steps]
    except Inconclusive as error:
        result["note"] = f"triage stopped, a test run proved nothing: {error}"
    _sh("git", "checkout", "--detach", "--force", args.bad)
    Path(args.out).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


def render_summary(result: dict, dry_run: bool) -> str:
    lines = [
        f"main is red at {result['bad_sha'][:8]} ([run]({result['run_url']})).",
        "",
        f"- failing tests reported by the run: {len(result['failed'])}",
        f"- passed on a re-run at the head (flaky, not bisected): {len(result['flaky'])}",
        f"- in the quarantine list: {len(result['quarantined'])}",
        f"- red in the CI run and again on a re-run at the head: {len(result['confirmed'])}",
    ]
    if result["unattributed_jobs"]:
        lines.append(
            f"- jobs that failed without a failing test (timeout, crash, collection): {', '.join(result['unattributed_jobs'])}"
        )
    if result.get("unreadable_jobs"):
        lines.append(f"- jobs whose test results could not be read: {', '.join(result['unreadable_jobs'])}")
    if result["note"]:
        lines.append(f"- note: {result['note']}")
    for culprit in result["culprits"]:
        pr = f"#{culprit['pr']}" if culprit["pr"] else culprit["short"]
        lines += [
            "",
            f"Culprit {pr} ({culprit['short']}): {culprit['subject']}",
            f"Bisected over {culprit['range']} commits. Failing tests:",
        ]
        lines += [f"- `{t}`" for t in culprit["tests"][:20]]
    for item in result["unresolved"]:
        lines.append(f"- `{item['test']}`: {item['reason']}")
    if dry_run:
        lines += ["", "Dry run: nothing was opened."]
    return "\n".join(lines)


def _today() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


def reverts_opened_today(repo: str) -> list[dict]:
    prs = (
        _gh_json(
            "pr", "list", "--repo", repo, "--state", "all", "--limit", "200", "--json", "headRefName,createdAt,state"
        )
        or []
    )
    return [p for p in prs if p["headRefName"].startswith(REVERT_BRANCH_PREFIX) and p["createdAt"].startswith(_today())]


def existing_prs_for_branch(repo: str, branch: str) -> list[dict]:
    return _gh_json("pr", "list", "--repo", repo, "--head", branch, "--state", "all", "--json", "number,state") or []


def pr_info(repo: str, number: int) -> dict:
    return _gh_json("pr", "view", str(number), "--repo", repo, "--json", "author,labels,title") or {}


def open_revert(repo: str, owner: str, culprit: dict, result: dict, dry_run: bool) -> str:
    pr = culprit["pr"]
    branch = f"{REVERT_BRANCH_PREFIX}{pr or 'direct'}-{culprit['short']}"
    info = pr_info(repo, pr) if pr else {}
    labels = {label["name"] for label in info.get("labels", [])}
    if labels & SKIPPED_REVERT_LABELS:
        return f"skipped: #{pr} is a release cut, revert it by hand if needed"
    existing = existing_prs_for_branch(repo, branch)
    if existing:
        return f"skipped: PR #{existing[0]['number']} ({existing[0]['state'].lower()}) already exists on {branch}"
    if len(reverts_opened_today(repo)) >= MAX_REVERTS_PER_DAY:
        return f"skipped: the cap of {MAX_REVERTS_PER_DAY} revert PRs a day is reached"
    author = (info.get("author") or {}).get("login", "")
    title = f"Revert #{pr}: {info.get('title', culprit['subject'])}"[:200] if pr else f"Revert {culprit['short']}"
    tests = "\n".join(f"- `{t}`" for t in culprit["tests"][:30])
    steps = "\n".join(
        f"- `{s['sha'][:8]}`: {'fails' if s['failing'] else 'passes'} ({len(s['tests'])} tests probed)"
        for s in result.get("steps", [])
    )
    mention = f" @{author}" if author else ""
    body = (
        f"Opened by the post-merge safety net. The full suite on `main` at `{result['bad_sha'][:8]}` failed ([run]({result['run_url']})) "
        f"and bisecting the first-parent history from the last green commit `{(result['good_sha'] or '')[:8]}` points at {culprit['short']}"
        f"{f' (#{pr})' if pr else ''}{mention}.\n\n"
        f"Failing tests (red in the CI run and again on a re-run at the head; each bisect step retries once before it counts as a failure):\n{tests}\n\n"
        f"Bisect steps over {culprit['range']} commits:\n{steps}\n\n"
        "Nothing merges this automatically. Review it, queue it, or close it and fix forward.\n\n"
        "🤖 Generated with [Claude Code](https://claude.com/claude-code)"
    )
    if dry_run:
        return f"dry-run: would open revert PR {branch} reverting {culprit['short']}, assigned to {owner}"
    _sh("git", "config", "user.name", "github-actions[bot]")
    _sh("git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com")
    _sh("git", "checkout", "-B", branch, "origin/main")
    revert = ["git", "revert", "--no-edit"] + (["-m", "1"] if culprit["merge"] else []) + [culprit["sha"]]
    proc = subprocess.run(revert, cwd=REPO_ROOT, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        _sh("git", "revert", "--abort", check=False)
        return f"revert of {culprit['short']} does not apply cleanly on main: {proc.stderr.strip()[:300]}"
    _sh("git", "push", "--force-with-lease", "origin", branch)
    created = _sh(
        "gh",
        "pr",
        "create",
        "--repo",
        repo,
        "--base",
        "main",
        "--head",
        branch,
        "--title",
        title,
        "--body",
        body,
        "--assignee",
        owner,
        "--reviewer",
        owner,
    ).stdout.strip()
    return created


def cmd_act(args: argparse.Namespace) -> int:
    args.owner = args.owner or quarantine_owner(REPO_ROOT / QUARANTINE_FILE)
    result_path = Path(args.result)
    if result_path.is_file():
        result = json.loads(result_path.read_text(encoding="utf-8"))
    else:
        result = empty_result(args.bad, args.run_url)
        result["note"] = "the triage job did not produce a result; read its log"
    summary = render_summary(result, args.dry_run)
    print(summary)
    summary_file = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_file:
        with open(summary_file, "a", encoding="utf-8") as handle:
            handle.write(summary + "\n")
    outcomes: dict[str, str] = {}
    for culprit in result["culprits"]:
        try:
            outcome = open_revert(args.repo, args.owner, culprit, result, args.dry_run)
        except (subprocess.CalledProcessError, RuntimeError, OSError) as error:
            outcome = f"failed: {error}"
        outcomes[culprit["short"]] = outcome
    if outcomes:
        print("\n".join(f"{short}: {outcome}" for short, outcome in outcomes.items()))
    previous = {"state": args.previous_state, "reported": json.loads(args.previous_reported)}
    keys = reported_keys(result)
    payloads = []
    if transition(previous["state"], STATE_RED):
        payloads.append(red_payload(args.repo, result, colour=args.red, max_tests=args.max_tests, dry_run=args.dry_run))
    if transition(previous["state"], STATE_RED) or should_report_bisect(previous, keys):
        payloads.append(bisect_payload(args.repo, result, outcomes, colour=args.red, dry_run=args.dry_run))
    write_payloads(args.slack_dir, payloads)
    write_state(args.state_out, STATE_RED, args.bad, args.run_id, keys)
    return 0


def cmd_green(args: argparse.Namespace) -> int:
    head = _gh_json("api", f"repos/{args.repo}/commits/main")["sha"]
    if head != args.sha:
        sizes = expected_matrix_sizes((REPO_ROOT / ".github/workflows" / CI_WORKFLOW).read_text(encoding="utf-8"))
        if not Github(args.repo).full_suiterecorded_pass(head, sizes):
            print(f"main moved to {head[:8]} after {args.sha[:8]} was tested; the next run decides")
            write_payloads(args.slack_dir, [])
            return 0
    payloads = []
    if transition(args.previous_state, STATE_GREEN):
        payloads.append(green_payload(args.repo, args.sha, args.run_url, colour=args.green, dry_run=args.dry_run))
    write_payloads(args.slack_dir, payloads)
    write_state(args.state_out, STATE_GREEN, args.sha, args.run_id, [])
    return 0


def cmd_dispatch(args: argparse.Namespace) -> int:
    started = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    marker = uuid.uuid4().hex[:12]
    _sh(
        "gh",
        "workflow",
        "run",
        CI_WORKFLOW,
        "--repo",
        args.repo,
        "--ref",
        args.ref,
        "-f",
        "suite_only=true",
        "-f",
        f"dispatch_id={marker}",
    )
    deadline = time.time() + args.timeout
    run: dict | None = None
    while time.time() < deadline and run is None:
        time.sleep(10)
        runs = _gh_lines(
            f"repos/{args.repo}/actions/workflows/{CI_WORKFLOW}/runs?event=workflow_dispatch&branch={args.ref}&created=>={started}&per_page=20",
            ".workflow_runs[] | {id, head_sha, status, conclusion, html_url, title: .display_title}",
        )
        runs = [r for r in runs if marker in r["title"]]
        run = runs[0] if runs else None
    if run is None:
        print("::error::the dispatched CI run never appeared")
        return 1
    while time.time() < deadline:
        run = _gh_json("api", f"repos/{args.repo}/actions/runs/{run['id']}") or run
        if run["status"] == "completed":
            break
        time.sleep(60)
    conclusion = run.get("conclusion") or "timed_out"
    _output(
        {
            "run_id": run["id"],
            "run_sha": run["head_sha"],
            "run_url": run["html_url"],
            "conclusion": conclusion,
            "install": " ".join(BASE_INSTALL),
            "nightly": "false",
        }
    )
    return 0


def adoptable(run: object) -> bool:
    return (
        isinstance(run, dict)
        and run.get("path", "").split("/")[-1].split("@")[0] == CI_WORKFLOW
        and run.get("head_branch") == ADOPTABLE_BRANCH
        and run.get("event") in ADOPTABLE_EVENTS
    )


def suite_jobs(repo: str, run_id: int) -> list[dict]:
    jobs = _gh_lines(f"repos/{repo}/actions/runs/{run_id}/jobs?per_page=100&filter=latest", ".jobs[]")
    return [job for job in jobs if is_test_job(job["name"])]


def jobs_settled(jobs: Sequence[dict]) -> bool:
    return bool(jobs) and all(job.get("status") == "completed" for job in jobs)


def jobs_conclusion(jobs: Sequence[dict]) -> str:
    return "failure" if any(job.get("conclusion") in FAILED_CONCLUSIONS for job in jobs) else "success"


def cmd_adopt(args: argparse.Namespace) -> int:
    deadline = time.time() + args.wait
    found = _gh_json("api", f"repos/{args.repo}/actions/runs/{args.run_id}")
    run = found if isinstance(found, dict) else {}
    jobs = suite_jobs(args.repo, args.run_id) if adoptable(run) else []
    while adoptable(run) and not jobs_settled(jobs) and time.time() < deadline:
        time.sleep(ADOPT_POLL_SECONDS)
        jobs = suite_jobs(args.repo, args.run_id)
    if not adoptable(run) or not jobs_settled(jobs):
        print(
            f"::error::run {args.run_id} is not a {CI_WORKFLOW} full-suite run on {ADOPTABLE_BRANCH} "
            f"(event {'/'.join(sorted(ADOPTABLE_EVENTS))}) whose test jobs finished"
        )
        return USAGE_ERROR_EXIT_CODE
    failed = [job["name"] for job in jobs if job.get("conclusion") in FAILED_CONCLUSIONS]
    _output(
        {
            "run_id": run["id"],
            "run_sha": run["head_sha"],
            "run_url": run["html_url"],
            "conclusion": jobs_conclusion(jobs),
            "install": " ".join(lane_install(failed)),
            "nightly": "true" if nightly_jobs(failed) else "false",
        }
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=DESCRIPTION)
    sub = parser.add_subparsers(dest="command", required=True)
    resolve = sub.add_parser("resolve")
    resolve.add_argument("--repo", required=True)
    resolve.set_defaults(func=cmd_resolve)
    dispatch = sub.add_parser("dispatch")
    dispatch.add_argument("--repo", required=True)
    dispatch.add_argument("--ref", default="main")
    dispatch.add_argument("--timeout", type=int, default=9000)
    dispatch.set_defaults(func=cmd_dispatch)
    adopt = sub.add_parser("adopt")
    adopt.add_argument("--repo", required=True)
    adopt.add_argument("--run-id", type=int, required=True)
    adopt.add_argument("--wait", type=int, default=0, help="seconds to wait for the run's test jobs to finish")
    adopt.set_defaults(func=cmd_adopt)
    triage = sub.add_parser("triage")
    triage.add_argument("--repo", required=True)
    triage.add_argument("--bad", required=True)
    triage.add_argument("--run-id", type=int, required=True)
    triage.add_argument("--out", required=True)
    triage.add_argument("--quarantine", default=QUARANTINE_FILE)
    triage.add_argument("--lookback", type=int, default=LOOKBACK_COMMITS)
    triage.set_defaults(func=cmd_triage)
    act = sub.add_parser("act")
    act.add_argument("--repo", required=True)
    act.add_argument("--result", required=True)
    act.add_argument("--owner", default="")
    act.add_argument("--bad", required=True)
    act.add_argument("--run-url", default="")
    act.add_argument("--run-id", required=True)
    act.add_argument("--previous-state", choices=[STATE_RED, STATE_GREEN, STATE_UNKNOWN], required=True)
    act.add_argument("--previous-reported", default="[]")
    act.add_argument("--slack-dir", required=True)
    act.add_argument("--state-out", required=True)
    act.add_argument("--red", required=True, help="attachment colour of a red main, #RRGGBB")
    act.add_argument("--max-tests", type=int, required=True)
    act.add_argument("--dry-run", action="store_true")
    act.set_defaults(func=cmd_act)
    green = sub.add_parser("green")
    green.add_argument("--repo", required=True)
    green.add_argument("--sha", required=True)
    green.add_argument("--run-url", default="")
    green.add_argument("--run-id", required=True)
    green.add_argument("--previous-state", choices=[STATE_RED, STATE_GREEN, STATE_UNKNOWN], required=True)
    green.add_argument("--slack-dir", required=True)
    green.add_argument("--state-out", required=True)
    green.add_argument("--green", required=True, help="attachment colour of a recovered main, #RRGGBB")
    green.add_argument("--dry-run", action="store_true")
    green.set_defaults(func=cmd_green)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
