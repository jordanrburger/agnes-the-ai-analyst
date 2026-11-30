#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import math
import os
import re
import statistics
import subprocess
import sys
import threading
import time
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import Any

from scripts.ci.shadow_recall import coverage_complete
from scripts.rc.slack_message import SECTION_LIMIT, escape, message
from scripts.rc.slack_message import field as slack_field

LINUX_RATES = {2: 0.006, 4: 0.012, 8: 0.022, 16: 0.042, 32: 0.082, 64: 0.162}
WINDOWS_RATE = 0.010
MACOS_RATE = 0.062
PRICING_VERSION = 2
DAYS_PER_MONTH = 30
RUNS_PAGE_SIZE = 100
RUNS_QUERY_CAP = 1000
DEFAULT_WINDOW_DAYS = 7
DEFAULT_REQUEST_BUDGET = 900
RATE_LIMIT_RESERVE = 100
FETCH_THREADS = 8
GH_RETRIES = 3
MAX_FAILED_SHARE = 0.05
SETTLE_DAYS = 1
LATEST_REPORT_FILE = "report-latest-{days}d.json"
REPORT_TITLES = {1: "CI daily", 7: "CI weekly"}
JOB_CACHE_FIELDS = 4
RETRY_BACKOFF_SECONDS = 3
TOP_JOBS = 10
SLACK_SECTION_HEADROOM = 200
WORKFLOW_NAME_LIMIT = 60
CI_WORKFLOW_PATH = ".github/workflows/ci.yml"
QUEUE_EVENT = "merge_group"
NIGHTLY_EVENT = "schedule"
TEST_JOB_SET_FILE = Path(__file__).with_name("test_job_set.json")
BUCKET_ORDER = ("pr", "merge_queue", "post_merge")
MATRIX_SUFFIX = re.compile(r"\s*\(.*\)$")
CORES = re.compile(r"(\d+)[- ]?cores?", re.IGNORECASE)
HOSTED_RUNNER_GROUP = "GitHub Actions"
HOSTED_LABEL = re.compile(r"^(ubuntu|windows|macos|xcode)-", re.IGNORECASE)
MACOS_LABEL = re.compile(r"^(macos|xcode)-", re.IGNORECASE)


COUNTER_LOCK = threading.Lock()


class CostError(Exception):
    pass


class RateLimited(CostError):
    pass


@dataclass
class Run:
    id: int
    workflow: str
    path: str
    event: str
    conclusion: str
    attempts: int
    created: datetime
    started: datetime | None
    updated: datetime | None
    branch: str = ""

    @property
    def stratum(self) -> tuple[str, str, str]:
        return (self.path, self.event, self.conclusion)

    @property
    def wall_minutes(self) -> float | None:
        if self.started is None or self.updated is None:
            return None
        return max((self.updated - self.started).total_seconds(), 0) / 60


@dataclass
class JobCost:
    name: str
    minutes: int
    rate: float
    self_hosted: bool = False

    @property
    def dollars(self) -> float:
        return self.minutes * self.rate


@dataclass
class Aggregate:
    minutes: float = 0.0
    dollars: float = 0.0
    runs: float = 0.0
    self_hosted_minutes: float = 0.0
    sampled: bool = False
    by_workflow: dict[str, list[float]] = field(default_factory=lambda: defaultdict(lambda: [0.0, 0.0]))
    by_event: dict[str, list[float]] = field(default_factory=lambda: defaultdict(lambda: [0.0, 0.0]))
    by_job: dict[str, list[float]] = field(default_factory=lambda: defaultdict(lambda: [0.0, 0.0]))
    test_minutes: dict[str, float] = field(default_factory=lambda: defaultdict(float))
    test_exact: dict[str, int] = field(default_factory=lambda: defaultdict(int))


def runner_rate(labels: list[str]) -> float:
    lowered = [label.lower() for label in labels]
    if "self-hosted" in lowered:
        return 0.0
    joined = " ".join(lowered)
    if "macos" in joined or any(MACOS_LABEL.match(label) for label in lowered):
        return MACOS_RATE
    if "windows" in joined:
        return WINDOWS_RATE
    match = CORES.search(joined)
    if match:
        cores = int(match.group(1))
        eligible = [size for size in LINUX_RATES if size >= cores]
        return LINUX_RATES[min(eligible)] if eligible else LINUX_RATES[max(LINUX_RATES)]
    return LINUX_RATES[2]


def billable_minutes(started: str | None, completed: str | None, conclusion: str | None) -> int:
    if conclusion == "skipped" or not started or not completed:
        return 0
    seconds = (parse_time(completed) - parse_time(started)).total_seconds()
    return math.ceil(seconds / 60) if seconds > 0 else 0


def is_self_hosted(job: dict[str, Any]) -> bool:
    group = job.get("runner_group_name")
    if group:
        return bool(group != HOSTED_RUNNER_GROUP)
    labels = [label.lower() for label in job.get("labels") or []]
    if not labels:
        return False
    return "self-hosted" in labels or not any(HOSTED_LABEL.match(label) for label in labels)


def job_cost(job: dict[str, Any]) -> JobCost:
    minutes = billable_minutes(job.get("started_at"), job.get("completed_at"), job.get("conclusion"))
    if is_self_hosted(job):
        return JobCost(job.get("name", ""), minutes, 0.0, True)
    return JobCost(job.get("name", ""), minutes, runner_rate(job.get("labels") or []))


def parse_time(value: str) -> datetime:
    return datetime.fromisoformat(value)


def iso(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def job_group(name: str) -> str:
    return MATRIX_SUFFIX.sub("", name) or name


def gh_call(command: list[str], counter: list[int] | None) -> str:
    stderr = ""
    for attempt in range(GH_RETRIES):
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        if counter is not None:
            with COUNTER_LOCK:
                counter[0] += 1
        if result.returncode == 0:
            return result.stdout
        stderr = result.stderr.strip()
        if "rate limit exceeded" in stderr:
            raise RateLimited(f"GitHub API rate limit exceeded: {stderr[:120]}")
        if "HTTP 4" in stderr and "HTTP 429" not in stderr:
            break
        time.sleep(RETRY_BACKOFF_SECONDS * (attempt + 1))
    raise CostError(f"{' '.join(command[:4])} failed: {stderr}")


def gh_bytes(args: list[str], counter: list[int] | None) -> bytes:
    result = subprocess.run(["gh", "api", *args], capture_output=True, check=False)
    if counter is not None:
        with COUNTER_LOCK:
            counter[0] += 1
    if result.returncode != 0:
        raise CostError(f"gh api {args[0][:60]} failed: {result.stderr.decode(errors='replace').strip()[:200]}")
    return result.stdout


def gh_json(args: list[str], counter: list[int] | None = None) -> Any:
    out = gh_call(["gh", "api", *args], counter)
    return json.loads(out) if out.strip() else None


def gh_lines(args: list[str], jq: str, counter: list[int] | None = None) -> list[str]:
    out = gh_call(["gh", "api", "--paginate", "--jq", jq, *args], counter)
    return [line for line in out.splitlines() if line]


def to_run(item: dict[str, Any]) -> Run:
    return Run(
        id=item["id"],
        workflow=(item.get("name") or item.get("path", ""))[:WORKFLOW_NAME_LIMIT],
        path=item.get("path", ""),
        event=item.get("event", ""),
        conclusion=item.get("conclusion") or "",
        attempts=item.get("run_attempt") or 1,
        created=parse_time(item["created_at"]),
        started=parse_time(item["run_started_at"]) if item.get("run_started_at") else None,
        updated=parse_time(item["updated_at"]) if item.get("updated_at") else None,
        branch=item.get("head_branch") or "",
    )


def list_runs_slice(start: datetime, end: datetime, counter: list[int], notes: list[str]) -> list[Run]:
    endpoint = f"repos/{{owner}}/{{repo}}/actions/runs?created={iso(start)}..{iso(end)}&per_page={RUNS_PAGE_SIZE}"
    first = gh_json([endpoint], counter)
    total = first["total_count"]
    if total > RUNS_QUERY_CAP and (end - start) > timedelta(minutes=1):
        middle = start + (end - start) / 2
        return list_runs_slice(start, middle, counter, notes) + list_runs_slice(middle, end, counter, notes)
    if total > RUNS_QUERY_CAP:
        notes.append(f"{total} runs share one minute at {iso(start)}; only {RUNS_QUERY_CAP} could be listed")
    runs = [to_run(item) for item in first["workflow_runs"]]
    page = 2
    while len(runs) < min(total, RUNS_QUERY_CAP):
        more = gh_json([f"{endpoint}&page={page}"], counter)["workflow_runs"]
        if not more:
            break
        runs.extend(to_run(item) for item in more)
        page += 1
    return runs


def list_runs(start: datetime, end: datetime, counter: list[int], notes: list[str]) -> list[Run]:
    chunks = []
    cursor = start
    while cursor < end:
        chunk_end = min(cursor + timedelta(days=1), end)
        chunks.append((cursor, chunk_end - timedelta(seconds=1)))
        cursor = chunk_end
    with ThreadPoolExecutor(max_workers=FETCH_THREADS) as pool:
        listed = pool.map(lambda chunk: list_runs_slice(chunk[0], chunk[1], counter, notes), chunks)
        runs = {run.id: run for chunk_runs in listed for run in chunk_runs}
    return [run for run in runs.values() if start <= run.created < end]


class JobCache:
    def __init__(self, directory: Path | None) -> None:
        self.directory = directory
        if directory is not None:
            directory.mkdir(parents=True, exist_ok=True)

    def _path(self, run_id: int, attempt: int) -> Path | None:
        return None if self.directory is None else self.directory / f"{run_id}-{attempt}-p{PRICING_VERSION}.json"

    def get(self, run_id: int, attempt: int) -> list[JobCost] | None:
        path = self._path(run_id, attempt)
        if path is None or not path.exists():
            return None
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
            if any(len(row) != JOB_CACHE_FIELDS for row in rows):
                return None
            return [JobCost(*row) for row in rows]
        except (ValueError, TypeError, OSError):
            return None

    def put(self, run_id: int, attempt: int, jobs: list[JobCost]) -> None:
        path = self._path(run_id, attempt)
        if path is not None:
            path.write_text(json.dumps([[j.name, j.minutes, j.rate, j.self_hosted] for j in jobs]), encoding="utf-8")


def fetch_attempt_jobs(run_id: int, attempt: int, counter: list[int]) -> list[JobCost]:
    jq = ".jobs[] | @json"
    endpoint = f"repos/{{owner}}/{{repo}}/actions/runs/{run_id}/attempts/{attempt}/jobs?per_page=100"
    return [job_cost(json.loads(line)) for line in gh_lines([endpoint], jq, counter)]


def attempt_jobs(run: Run, attempt: int, cache: JobCache, counter: list[int]) -> list[JobCost]:
    cached = cache.get(run.id, attempt)
    if cached is not None:
        return cached
    jobs = fetch_attempt_jobs(run.id, attempt, counter)
    cache.put(run.id, attempt, jobs)
    return jobs


def uncached_attempts(run: Run, cache: JobCache) -> int:
    return sum(1 for attempt in range(1, run.attempts + 1) if cache.get(run.id, attempt) is None)


def run_size(run: Run) -> float:
    return (run.wall_minutes or 0.0) + 1.0


def allocate_slots(
    sizes: dict[tuple[str, str, str], float], caps: dict[tuple[str, str, str], int], slots: int
) -> dict[tuple[str, str, str], int]:
    shares: dict[tuple[str, str, str], float] = {}
    open_keys = sorted(key for key in sizes if caps[key] > 0)
    remaining = float(min(slots, sum(caps[key] for key in open_keys)))
    while open_keys:
        total = sum(sizes[key] for key in open_keys)
        capped = [key for key in open_keys if remaining * sizes[key] / total >= caps[key]]
        if not capped:
            for key in open_keys:
                shares[key] = remaining * sizes[key] / total
            break
        for key in capped:
            shares[key] = float(caps[key])
            remaining -= caps[key]
        open_keys = [key for key in open_keys if key not in capped]
    granted = {key: int(shares.get(key, 0.0)) for key in sizes}
    leftover = min(slots, sum(caps.values())) - sum(granted.values())
    by_remainder = sorted(shares, key=lambda key: (-(shares[key] - granted[key]), -sizes[key], key))
    for key in by_remainder:
        if leftover <= 0:
            break
        if shares[key] - granted[key] > 0 and granted[key] < caps[key]:
            granted[key] += 1
            leftover -= 1
    return granted


def pick_sample(
    runs: list[Run], cache: JobCache, budget: int
) -> tuple[list[Run], dict[tuple[str, str, str], float], int]:
    needed = sum(uncached_attempts(run, cache) for run in runs)
    weights: dict[tuple[str, str, str], float] = {}
    if needed <= budget:
        return list(runs), weights, 0
    mandatory = {run.id for run in runs if run.path == CI_WORKFLOW_PATH and uncached_attempts(run, cache) > 0}
    mandatory_needed = sum(uncached_attempts(run, cache) for run in runs if run.id in mandatory)
    if mandatory_needed > budget:
        mandatory = set()
        mandatory_needed = 0
    strata: dict[tuple[str, str, str], list[Run]] = defaultdict(list)
    for run in runs:
        if uncached_attempts(run, cache) > 0 and run.id not in mandatory:
            strata[run.stratum].append(run)
    sizes = {key: sum(run_size(run) for run in members) for key, members in strata.items()}
    slots = allocate_slots(
        sizes, {key: len(members) for key, members in strata.items()}, max(budget - mandatory_needed, 0)
    )
    chosen: set[int] = set()
    unsampled = 0
    for stratum, members in strata.items():
        want = min(slots.get(stratum, 0), len(members))
        if want == 0:
            unsampled += len(members)
            continue
        members.sort(key=lambda r: (run_size(r), r.id))
        step = len(members) / want
        picked = [members[min(int(i * step + step / 2), len(members) - 1)] for i in range(want)]
        chosen.update(run.id for run in picked)
        weights[stratum] = sizes[stratum] / sum(run_size(run) for run in picked)
    kept = [run for run in runs if uncached_attempts(run, cache) == 0 or run.id in chosen or run.id in mandatory]
    return kept, weights, unsampled


def collect_jobs(runs: list[Run], cache: JobCache, counter: list[int], notes: list[str]) -> dict[int, list[JobCost]]:
    def work(run: Run) -> tuple[int, list[JobCost] | None]:
        jobs: list[JobCost] = []
        try:
            for attempt in range(1, run.attempts + 1):
                jobs.extend(attempt_jobs(run, attempt, cache, counter))
        except RateLimited:
            raise
        except CostError:
            return run.id, None
        return run.id, jobs

    with ThreadPoolExecutor(max_workers=FETCH_THREADS) as pool:
        fetched = dict(pool.map(work, runs))
    failed = sum(1 for jobs in fetched.values() if jobs is None)
    if failed > len(runs) * MAX_FAILED_SHARE:
        raise CostError(f"{failed} of {len(runs)} runs could not be read from the API")
    if failed:
        notes.append(f"{failed} runs could not be read from the API and were left out")
    return {run_id: jobs for run_id, jobs in fetched.items() if jobs is not None}


def aggregate(
    runs: list[Run],
    jobs_by_run: dict[int, list[JobCost]],
    weights: dict[tuple[str, str, str], float],
    cache_hit: set[int],
    job_set: dict[str, Any] | None = None,
) -> Aggregate:
    job_set = load_job_set() if job_set is None else job_set
    agg = Aggregate()
    sampled_runs: dict[tuple[str, str, str], list[Run]] = defaultdict(list)
    for run in runs:
        if run.id in jobs_by_run:
            weight = 1.0 if run.id in cache_hit else weights.get(run.stratum, 1.0)
            if weight != 1.0:
                agg.sampled = True
            sampled_runs[run.stratum].append(run)
            bucket = suite_bucket(run, job_set)
            if bucket and weight == 1.0:
                agg.test_exact[bucket] += 1
            for job in jobs_by_run[run.id]:
                minutes = job.minutes * weight
                if bucket and job_group(job.name) in job_set["jobs"]:
                    agg.test_minutes[bucket] += minutes
                dollars = job.dollars * weight
                agg.minutes += minutes
                agg.dollars += dollars
                if job.self_hosted:
                    agg.self_hosted_minutes += minutes
                for table, key in (
                    (agg.by_workflow, run.workflow),
                    (agg.by_event, run.event),
                    (agg.by_job, f"{run.workflow} / {job_group(job.name)}"),
                ):
                    table[key][0] += minutes
                    table[key][1] += dollars
    agg.runs = len(runs)
    return agg


def load_job_set() -> dict[str, Any]:
    data = json.loads(TEST_JOB_SET_FILE.read_text(encoding="utf-8"))
    data["jobs"] = frozenset(data["jobs"])
    return data


def suite_bucket(run: Run, job_set: dict[str, Any]) -> str | None:
    if run.path != job_set["workflow_path"]:
        return None
    post = job_set["post_merge"]
    if run.event in post["events"]:
        return post["bucket"] if run.branch == post["branch"] else None
    return job_set["buckets"].get(run.event)


def suite_run_counts(runs: list[Run], job_set: dict[str, Any]) -> dict[str, int]:
    counts = {bucket: 0 for bucket in BUCKET_ORDER}
    for run in runs:
        bucket = suite_bucket(run, job_set)
        if bucket and run.conclusion:
            counts[bucket] += 1
    return counts


def suite_minutes_summary(
    current: Aggregate, runs: list[Run], merged: int | None, job_set: dict[str, Any] | None = None
) -> dict[str, Any]:
    job_set = load_job_set() if job_set is None else job_set
    minutes = {bucket: round(current.test_minutes.get(bucket, 0.0)) for bucket in BUCKET_ORDER}
    total = sum(minutes.values())
    per_pr = {bucket: round(value / merged, 1) if merged else None for bucket, value in minutes.items()}
    return {
        "minutes": {**minutes, "total": total},
        "runs": suite_run_counts(runs, job_set),
        "runs_counted_exactly": {bucket: current.test_exact.get(bucket, 0) for bucket in BUCKET_ORDER},
        "per_merged_pr": {**per_pr, "total": round(total / merged, 1) if merged else None},
        "jobs": sorted(job_set["jobs"]),
    }


def selector_recall(data: dict[str, Any], pr_selector: str) -> dict[str, Any] | None:
    if pr_selector != "coverage":
        return data["overall"]
    section = data.get("coverage_selector")
    if not section or not coverage_complete(section) or "pr_lane" not in section:
        return None
    if section["defect_runs_evaluated"] != section["defect_runs"]:
        return None
    return section["pr_lane"]["overall"]


def latest_recall(pr_selector: str, counter: list[int] | None = None) -> dict[str, Any] | None:
    config = load_job_set()["recall"]
    try:
        runs = gh_json(
            [
                f"repos/{{owner}}/{{repo}}/actions/workflows/{config['workflow']}/runs"
                "?status=success&branch=main&per_page=1&exclude_pull_requests=true"
            ],
            counter,
        )["workflow_runs"]
        if not runs:
            return None
        artifacts = gh_json(
            [f"repos/{{owner}}/{{repo}}/actions/runs/{runs[0]['id']}/artifacts?name={config['artifact']}"], counter
        )["artifacts"]
        usable = [a for a in artifacts if not a.get("expired")]
        if not usable:
            return None
        raw = gh_bytes([f"repos/{{owner}}/{{repo}}/actions/artifacts/{usable[0]['id']}/zip"], counter)
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            data = json.loads(archive.read(config["file"]))
        overall = selector_recall(data, pr_selector)
        if overall is None:
            return None
        return {
            "selector": "coverage" if pr_selector == "coverage" else "impacted",
            "change_level": overall["change_level_recall"],
            "test_level": overall["test_level_recall"],
            "runs_replayed": overall["runs_replayed"],
            "window_days": data.get("window_days"),
            "date": (data.get("generated_at") or runs[0]["created_at"])[:10],
        }
    except (CostError, KeyError, ValueError, zipfile.BadZipFile, IndexError, TypeError):
        return None


def run_rate(dollars: float, days: float) -> float:
    return dollars / days * DAYS_PER_MONTH if days > 0 else 0.0


def percentile(values: list[float], fraction: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[min(math.ceil(fraction * len(ordered)) - 1, len(ordered) - 1)]


def quality(runs: list[Run]) -> dict[str, Any]:
    queue = [r for r in runs if r.path == CI_WORKFLOW_PATH and r.event == QUEUE_EVENT]
    decided = [r for r in queue if r.conclusion in ("success", "failure")]
    wall = [m for r in queue if r.conclusion in ("success", "failure") and (m := r.wall_minutes) is not None]
    nightly = [r for r in runs if r.path == CI_WORKFLOW_PATH and r.event == NIGHTLY_EVENT and r.conclusion]
    reruns = [r for r in runs if r.attempts > 1 and r.conclusion]
    return {
        "queue_runs": len(queue),
        "queue_decided": len(decided),
        "queue_pass_rate": (sum(1 for r in decided if r.conclusion == "success") / len(decided)) if decided else None,
        "queue_wall_median_min": statistics.median(wall) if wall else None,
        "queue_wall_p90_min": percentile(wall, 0.9),
        "nightly_runs": len(nightly),
        "nightly_green": sum(1 for r in nightly if r.conclusion == "success"),
        "rerun_runs": len(reruns),
        "rerun_green": sum(1 for r in reruns if r.conclusion == "success"),
    }


def merged_prs(start: datetime, end: datetime, repo: str, counter: list[int]) -> int | None:
    query = f"repo:{repo} is:pr is:merged merged:{iso(start)}..{iso(end)}"
    try:
        data = gh_json(["-X", "GET", "search/issues", "-f", f"q={query}", "-f", "per_page=1"], counter)
    except CostError:
        return None
    return data["total_count"]


def gh_repo_name() -> str:
    result = subprocess.run(
        ["gh", "repo", "view", "--json", "nameWithOwner", "--jq", ".nameWithOwner"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode != 0:
        raise CostError(result.stderr.strip())
    return result.stdout.strip()


def billing_cost(org: str, repo: str, start: datetime, end: datetime) -> float | None:
    total = 0.0
    day = start.replace(hour=0, minute=0, second=0, microsecond=0)
    while day < end:
        args = [
            "-X",
            "GET",
            f"organizations/{org}/settings/billing/usage",
            "-f",
            f"year={day.year}",
            "-f",
            f"month={day.month}",
            "-f",
            f"day={day.day}",
        ]
        try:
            data = gh_json(args)
        except CostError:
            return None
        for item in data.get("usageItems", []):
            if item.get("product") == "actions" and item.get("repositoryName") == repo:
                total += float(item.get("netAmount") or 0)
        day += timedelta(days=1)
    return total


def window_report(
    start: datetime,
    end: datetime,
    budget: int,
    cache: JobCache,
    counter: list[int],
    notes: list[str],
    runs: list[Run] | None = None,
) -> tuple[Aggregate, list[Run]]:
    runs = list_runs(start, end, counter, notes) if runs is None else runs
    finished = [r for r in runs if r.conclusion]
    in_progress = len(runs) - len(finished)
    if in_progress:
        notes.append(f"{in_progress} runs still in progress at {iso(start)}..{iso(end)} were not costed")
    cache_hit = {r.id for r in finished if uncached_attempts(r, cache) == 0}
    kept, weights, unsampled = pick_sample(finished, cache, budget)
    if unsampled:
        notes.append(f"{unsampled} runs fell outside the request budget and were not costed; spend is understated")
    jobs = collect_jobs(kept, cache, counter, notes)
    return aggregate(kept, jobs, weights, cache_hit), runs


def rate_limit_remaining() -> int | None:
    try:
        return int(gh_json(["rate_limit"])["resources"]["core"]["remaining"])
    except (CostError, KeyError, ValueError, TypeError):
        return None


def money(value: float) -> str:
    return f"${value:,.0f}"


def money_cents(value: float) -> str:
    return f"${value:,.2f}"


def rate_and_budget(report: dict[str, Any]) -> tuple[str, str]:
    rate, budget = report["run_rate_usd"], report["budget_usd"]
    if money(rate) == money(budget) and rate != budget:
        return money_cents(rate), money_cents(budget)
    return money(rate), money(budget)


def top_table(table: dict[str, list[float]], limit: int) -> list[tuple[str, float, float]]:
    ranked = sorted(table.items(), key=lambda item: item[1][1], reverse=True)[:limit]
    return [(name, minutes, dollars) for name, (minutes, dollars) in ranked]


def previous_window(aggregate_: Aggregate, runs: list[Run], merged: int | None) -> dict[str, Any]:
    return {
        "dollars": aggregate_.dollars,
        "runs": len(runs),
        "merged_prs": merged,
        "quality": quality(runs),
        "sampled": aggregate_.sampled,
    }


def stored_previous(cache_dir: Path | None, days: int, boundary: datetime) -> dict[str, Any] | None:
    if cache_dir is None:
        return None
    path = cache_dir / LATEST_REPORT_FILE.format(days=days)
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        ended = parse_time(stored["ended"])
    except (OSError, ValueError, KeyError):
        return None
    if stored.get("days") != days or ended != boundary or stored.get("pricing_version") != PRICING_VERSION:
        return None
    return {
        "dollars": stored["dollars"],
        "runs": stored["runs"],
        "merged_prs": stored["merged_prs"],
        "quality": stored["quality"],
        "sampled": stored["sampled"],
    }


def build_report(
    current: Aggregate,
    previous: dict[str, Any],
    days: int,
    budget_usd: float,
    merged_now: int | None,
    runs_now: list[Run],
    billing: float | None,
    requests_used: int,
    notes: list[str],
    sampled_note: str | None,
    ended: datetime,
    tests: dict[str, Any] | None = None,
    recall: dict[str, Any] | None = None,
) -> dict[str, Any]:
    rate = run_rate(current.dollars, days)
    prev_rate = run_rate(previous["dollars"], days)
    return {
        "days": days,
        "ended": iso(ended),
        "started": iso(ended - timedelta(days=days)),
        "budget_usd": budget_usd,
        "minutes": round(current.minutes),
        "self_hosted_minutes": round(current.self_hosted_minutes),
        "dollars": round(current.dollars, 2),
        "run_rate_usd": round(rate, 2),
        "previous_dollars": round(previous["dollars"], 2),
        "previous_run_rate_usd": round(prev_rate, 2),
        "change_pct": round((rate - prev_rate) / prev_rate * 100, 1) if prev_rate else None,
        "over_budget": rate > budget_usd,
        "billing_usd": billing,
        "runs": len(runs_now),
        "previous_runs": previous["runs"],
        "merged_prs": merged_now,
        "previous_merged_prs": previous["merged_prs"],
        "runs_per_merged_pr": round(len(runs_now) / merged_now, 1) if merged_now else None,
        "dollars_per_merged_pr": round(current.dollars / merged_now, 2) if merged_now else None,
        "by_workflow": [list(row) for row in top_table(current.by_workflow, 20)],
        "by_event": [list(row) for row in top_table(current.by_event, 20)],
        "top_jobs": [list(row) for row in top_table(current.by_job, TOP_JOBS)],
        "quality": quality(runs_now),
        "previous_quality": previous["quality"],
        "test_minutes": tests,
        "recall": recall,
        "sampled": current.sampled or previous["sampled"],
        "sampled_note": sampled_note,
        "requests_used": requests_used,
        "notes": notes,
    }


def fmt_pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def fmt_num(value: float | None, suffix: str = "") -> str:
    return "n/a" if value is None else f"{value:.1f}{suffix}"


BUCKET_LABELS = {"pr": "PR", "merge_queue": "merge queue", "post_merge": "post-merge", "total": "total"}


def suite_minutes_text(report: dict[str, Any]) -> str | None:
    tests = report.get("test_minutes")
    if not tests:
        return None
    merged = report["merged_prs"]
    per_pr = tests["per_merged_pr"]
    if merged is None:
        head = "n/a per merged PR (merged PR count unavailable)"
    elif not merged:
        head = "n/a per merged PR (no merged PRs)"
    else:
        head = f"{per_pr['total']:,.0f} per merged PR"
    parts = ", ".join(
        f"{BUCKET_LABELS[bucket]} {tests['minutes'][bucket]:,} min ({tests['runs'][bucket]} runs)"
        for bucket in BUCKET_ORDER
    )
    count = "n/a" if merged is None else f"{merged}"
    runs_total = sum(tests["runs"].values())
    exact_total = sum(tests.get("runs_counted_exactly", {}).values())
    basis = (
        "every run counted from its jobs"
        if exact_total == runs_total
        else f"estimate: {exact_total} of {runs_total} runs counted from their jobs, the rest extrapolated or missing"
    )
    return f"Test job-minutes: {head}; {tests['minutes']['total']:,} min over {count} merged PRs. {parts} ({basis})"


def recall_text(report: dict[str, Any]) -> str:
    recall = report.get("recall")
    if not recall:
        return "Selection recall: not available (no complete weekly recall report for the active PR selector)"
    return (
        f"Selection recall, {recall['selector']} selector (weekly, {recall['date']}): change-level {fmt_pct(recall['change_level'])}, "
        f"test-level {fmt_pct(recall['test_level'])}, {recall['runs_replayed']} runs replayed"
    )


def render_table(title: str, rows: list[list[Any]], total_dollars: float) -> list[str]:
    lines = [f"**{title}**", "", "| Name | Minutes | Dollars | Share |", "| --- | ---: | ---: | ---: |"]
    for name, minutes, dollars in rows:
        share = dollars / total_dollars * 100 if total_dollars else 0
        lines.append(f"| {name} | {minutes:,.0f} | {money(dollars)} | {share:.0f}% |")
    return lines + [""]


def render_markdown(report: dict[str, Any], test_level_text: str) -> str:
    days = report["days"]
    q = report["quality"]
    pq = report["previous_quality"]
    merged = report["merged_prs"] if report["merged_prs"] is not None else "n/a"
    per_pr = report["dollars_per_merged_pr"]
    per_pr_text = money(per_pr) if per_pr is not None else "n/a"
    lines = [
        f"## CI cost and quality, {report['started'][:10]} to {report['ended'][:10]} UTC ({day_count(days)})",
        "",
        "### Cost",
        "",
        f"- Spend (estimate from job minutes): **{money(report['dollars'])}** over {report['minutes']:,} runner-minutes",
        "- Self-hosted runner minutes (paid on the cloud bill, not in the spend above): "
        + f"{report.get('self_hosted_minutes', 0):,}",
        f"- Monthly run-rate ({days}-day spend / {days} x {DAYS_PER_MONTH}): **{money(report['run_rate_usd'])}** "
        + f"against a budget of {money(report['budget_usd'])}",
        f"- Previous {day_count(days)}: {money(report['previous_dollars'])} "
        + f"(run-rate {money(report['previous_run_rate_usd'])}, change {fmt_num(report['change_pct'], '%')})",
    ]
    if report["billing_usd"] is not None:
        lines.append(f"- Billing usage API for the same window: {money(report['billing_usd'])} (source of truth)")
    else:
        lines.append("- Billing usage API: not available to this token; the estimate above is the figure used")
    lines.append(
        f"- Workflow runs: {report['runs']:,} (previous {report['previous_runs']:,}); merged PRs: {merged}; "
        + f"runs per merged PR: {fmt_num(report['runs_per_merged_pr'])}; dollars per merged PR: {per_pr_text}"
    )
    tests_line = suite_minutes_text(report)
    if tests_line:
        lines.append(f"- {tests_line}")
        lines.append(f"- {recall_text(report)}")
    if report["sampled"]:
        lines.append(f"- **Sampled**: {report['sampled_note']}")
    lines.append("")
    lines += render_table("By workflow", report["by_workflow"], report["dollars"])
    lines += render_table("By event", report["by_event"], report["dollars"])
    lines += render_table(f"Top {TOP_JOBS} jobs (matrix legs grouped)", report["top_jobs"], report["dollars"])
    lines += [
        "### Quality",
        "",
        "| Signal | This window | Previous |",
        "| --- | ---: | ---: |",
        f"| Merge-queue runs (decided) | {q['queue_decided']} | {pq['queue_decided']} |",
        f"| Merge-queue pass rate | {fmt_pct(q['queue_pass_rate'])} | {fmt_pct(pq['queue_pass_rate'])} |",
        quality_row("Queue run wall time, median", q["queue_wall_median_min"], pq["queue_wall_median_min"]),
        quality_row("Queue run wall time, p90", q["queue_wall_p90_min"], pq["queue_wall_p90_min"]),
        f"| Nightly full-suite green nights | {q['nightly_green']} of {q['nightly_runs']} "
        + f"| {pq['nightly_green']} of {pq['nightly_runs']} |",
        f"| Runs that needed a rerun (ended green) | {q['rerun_runs']} ({q['rerun_green']}) "
        + f"| {pq['rerun_runs']} ({pq['rerun_green']}) |",
        "",
        f"Test-level numbers: {test_level_text}",
        "",
        f"_API requests used: {report['requests_used']}._",
    ]
    lines += [f"- Note: {note}" for note in report["notes"]]
    return "\n".join(lines) + "\n"


def quality_row(label: str, current: float | None, previous: float | None) -> str:
    return f"| {label} | {fmt_num(current, ' min')} | {fmt_num(previous, ' min')} |"


def test_level_text() -> str:
    configured = all(
        os.environ.get(name)
        for name in (
            "KEBOOLA_CI_TEST_RESULTS_API_URL",
            "KEBOOLA_CI_TEST_RESULTS_BUCKET",
            "KEBOOLA_CI_TEST_RESULTS_STORAGE_TOKEN",
        )
    )
    if configured:
        return "the Keboola test-results tables are configured, but this report has no read path for them yet."
    return "skipped, the Keboola test-results tables are not configured (variables and secret from the CI test results upload)."


def bounded(lines: list[str], more: str) -> str:
    budget = SECTION_LIMIT - SLACK_SECTION_HEADROOM
    kept: list[str] = []
    used = 0
    for line in lines:
        if used + len(line) + 1 > budget:
            break
        kept.append(line)
        used += len(line) + 1
    if len(lines) > len(kept):
        kept.append(f"• and {len(lines) - len(kept)} more {more}")
    return "\n".join(kept)


def day_count(days: int) -> str:
    return "1 day" if days == 1 else f"{days} days"


def report_title(days: int) -> str:
    return REPORT_TITLES.get(days, f"CI, {day_count(days)}")


def slack_payload(
    report: dict[str, Any], *, green: str, red: str, max_drivers: int, withhold_details: bool = False
) -> dict[str, Any]:
    days = report["days"]
    q = report["quality"]
    pq = report["previous_quality"]
    over = report["over_budget"]
    change = fmt_num(report["change_pct"], "%")
    verdict = "above" if over else "within"
    rate_text, budget_text = rate_and_budget(report)
    headline = f"{report_title(days)}: {money(report['dollars'])} in {day_count(days)}, run-rate {rate_text} {verdict} the {budget_text} budget"
    fields = [
        slack_field(f"Spend, {day_count(days)}", money(report["dollars"])),
        slack_field("Monthly run-rate", f"{rate_text} ({verdict} {budget_text} budget)"),
        slack_field(
            f"Previous {day_count(days)}",
            f"{money(report['previous_dollars'])}, run-rate {money(report['previous_run_rate_usd'])}, change {change}",
        ),
        slack_field("Window", f"{report['started'][:10]} to {report['ended'][:10]} UTC"),
    ]
    if report.get("self_hosted_minutes"):
        fields.append(
            slack_field("Self-hosted minutes", f"{report['self_hosted_minutes']:,} (cloud bill, not in the spend)")
        )
    if withhold_details:
        drivers = "withheld: the job names matched a secret pattern, so they stay in the run's report artifact."
    else:
        rows = report["top_jobs"][:max_drivers]
        drivers = "\n".join(
            f"• {escape(name)}: {money(dollars)} ({minutes:,.0f} min)" for name, minutes, dollars in rows
        )
    quality_lines = "\n".join(
        [
            (
                f"• Merge-queue pass rate: {fmt_pct(q['queue_pass_rate'])} of {q['queue_decided']} runs "
                f"(previous {fmt_pct(pq['queue_pass_rate'])})"
            ),
            (
                f"• Queue wall time: median {fmt_num(q['queue_wall_median_min'], ' min')}, "
                f"p90 {fmt_num(q['queue_wall_p90_min'], ' min')}"
            ),
            f"• Green nights: {q['nightly_green']} of {q['nightly_runs']}",
            f"• Runs that needed a rerun: {q['rerun_runs']} ({q['rerun_green']} ended green)",
        ]
    )
    sections = [slack_field("Top cost drivers", drivers), slack_field("Quality", quality_lines)]
    tests_line = suite_minutes_text(report)
    if tests_line:
        sections.insert(
            1, slack_field("Test cost per merged PR", f"{escape(tests_line)}\n{escape(recall_text(report))}")
        )
    if report["notes"]:
        headline += " (figures incomplete)"
        listed = [f"• {escape(note)}" for note in report["notes"]]
        sections.append(slack_field("Incomplete figures", bounded(listed, "notes in the report artifact")))
    if report["sampled"]:
        sections.append(slack_field("Sampled", "yes: figures are extrapolated and carry sampling error."))
    else:
        sections.append(slack_field("Sampled", "no: every run in the windows was counted."))
    return message(headline, sections, colour=red if over else green, fields=fields)


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Estimate GitHub Actions spend and CI quality for the current repository."
    )
    parser.add_argument("--days", type=int, default=DEFAULT_WINDOW_DAYS)
    parser.add_argument("--budget", type=float, default=float(os.environ.get("CI_MONTHLY_BUDGET_USD") or 3000))
    parser.add_argument("--pr-selector", default="", help="the PR_SELECTION repository variable; coverage or impacted")
    parser.add_argument("--until", type=date.fromisoformat, default=None, help="end of the window, UTC date, exclusive")
    parser.add_argument("--max-requests", type=int, default=DEFAULT_REQUEST_BUDGET)
    parser.add_argument("--cache-dir", type=Path, default=None)
    parser.add_argument("--org", default=None)
    parser.add_argument("--markdown", type=Path, default=None)
    parser.add_argument("--json", type=Path, default=None)
    parser.add_argument(
        "--slack-from", type=Path, default=None, help="build the Slack payload from a report JSON and exit"
    )
    parser.add_argument("--slack-out", type=Path, default=None)
    parser.add_argument("--green", default=None, help="attachment colour under budget, #RRGGBB")
    parser.add_argument("--red", default=None, help="attachment colour over budget, #RRGGBB")
    parser.add_argument("--max-drivers", type=int, default=None, help="cost drivers listed in the message")
    parser.add_argument("--withhold-details", action="store_true", help="leave the job names out of the message")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    if args.slack_from:
        missing = [n for n in ("slack_out", "green", "red", "max_drivers") if getattr(args, n) is None]
        if missing:
            print(f"actions_cost: --slack-from needs {', '.join(missing)}", file=sys.stderr)
            return 2
        payload = slack_payload(
            json.loads(args.slack_from.read_text(encoding="utf-8")),
            green=args.green,
            red=args.red,
            max_drivers=args.max_drivers,
            withhold_details=args.withhold_details,
        )
        args.slack_out.write_text(json.dumps(payload), encoding="utf-8")
        return 0
    counter = [0]
    notes: list[str] = []
    today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    window_end = today - timedelta(days=SETTLE_DAYS)
    if args.until:
        window_end = datetime(args.until.year, args.until.month, args.until.day, tzinfo=UTC)
    boundary = window_end - timedelta(days=args.days)
    earliest = boundary - timedelta(days=args.days)
    cache = JobCache(args.cache_dir)
    try:
        remaining = rate_limit_remaining()
        budget = args.max_requests
        if remaining is not None:
            budget = max(min(budget, remaining - RATE_LIMIT_RESERVE), 0)
        runs_now = list_runs(boundary, window_end, counter, notes)
        stored = stored_previous(args.cache_dir, args.days, boundary)
        runs_prev = [] if stored else list_runs(earliest, boundary, counter, notes)
        job_budget = max(budget - counter[0] - 10, 0)
        needed = sum(uncached_attempts(r, cache) for r in runs_now + runs_prev if r.conclusion)
        sampled_note = None
        if needed > job_budget:
            sampled_note = (
                f"{needed:,} job requests were needed but the budget allows {job_budget:,}; runs were sampled per "
                "(workflow, event, conclusion) and extrapolated, so figures carry sampling error"
            )
        share = 1.0 if stored else 0.6
        current, _ = window_report(boundary, window_end, int(job_budget * share), cache, counter, notes, runs_now)
        repo = os.environ.get("GITHUB_REPOSITORY") or gh_repo_name()
        merged_now = merged_prs(boundary, window_end, repo, counter)
        if stored:
            previous = stored
        else:
            earlier, _ = window_report(earliest, boundary, int(job_budget * 0.4), cache, counter, notes, runs_prev)
            previous = previous_window(earlier, runs_prev, merged_prs(earliest, boundary, repo, counter))
        org = args.org or repo.split("/")[0]
        billing = billing_cost(org, repo.split("/")[1], boundary, window_end)
        tests = suite_minutes_summary(current, runs_now, merged_now)
        recall = latest_recall(args.pr_selector, counter)
    except CostError as exc:
        print(f"actions_cost: {exc}", file=sys.stderr)
        return 1
    report = build_report(
        current,
        previous,
        args.days,
        args.budget,
        merged_now,
        runs_now,
        billing,
        counter[0],
        notes,
        sampled_note,
        window_end,
        tests,
        recall,
    )
    markdown = render_markdown(report, test_level_text())
    print(markdown)
    if args.markdown:
        args.markdown.write_text(markdown, encoding="utf-8")
    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.cache_dir:
        latest = {
            "ended": report["ended"],
            "days": args.days,
            "pricing_version": PRICING_VERSION,
            "dollars": report["dollars"],
            "runs": report["runs"],
            "merged_prs": merged_now,
            "quality": report["quality"],
            "sampled": report["sampled"],
        }
        (args.cache_dir / LATEST_REPORT_FILE.format(days=args.days)).write_text(json.dumps(latest), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
