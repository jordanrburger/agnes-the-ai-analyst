#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ast
import json
import math
import sys
from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))

from scripts.ci.test_data import Source, open_source, window_start

DEFAULT_WINDOW_DAYS = 14
DEFAULT_TOP = 20
DEFAULT_MIN_EVENTS = 2
DEFAULT_MIN_SCORE = 0.03
PRIOR_EVENTS = 0.5
PRIOR_RUNS = 50.0
FAILED = frozenset({"failed", "error"})
ROSTER_SHARE = 0.5
RERUN_PASS = "rerun_pass"
SAME_COMMIT_MIXED = "same_commit_mixed"
UNRELATED_THEN_PASS = "unrelated_failure_then_pass"
EVENT_WEIGHTS = {RERUN_PASS: 1.0, SAME_COMMIT_MIXED: 1.0, UNRELATED_THEN_PASS: 0.5}
QUARANTINE_DAYS = 14


@dataclass(frozen=True)
class Result:
    run_id: str
    run_attempt: str
    event: str
    head_sha: str
    base_sha: str
    job: str
    shard: str
    outcome: str
    passed_on_rerun: bool
    recorded_at: str

    @property
    def failed(self) -> bool:
        return self.outcome in FAILED

    @property
    def attempt(self) -> tuple[str, str]:
        return (self.run_id, self.run_attempt)


@dataclass
class Attempt:
    run_id: str
    run_attempt: str
    event: str
    head_sha: str
    base_sha: str
    recorded_at: str
    jobs: set[tuple[str, str]] = field(default_factory=set)
    pr_number: str = ""
    empty_jobs: set[tuple[str, str]] = field(default_factory=set)

    @property
    def key(self) -> tuple[str, str]:
        return (self.run_id, self.run_attempt)

    @property
    def has_empty_job(self) -> bool:
        return bool(self.empty_jobs)


def expected_rosters(attempts: list[Attempt]) -> dict[str, set[tuple[str, str]]]:
    seen: dict[str, dict[tuple[str, str], int]] = defaultdict(lambda: defaultdict(int))
    totals: dict[str, int] = defaultdict(int)
    for attempt in attempts:
        totals[attempt.event] += 1
        for job in attempt.jobs:
            seen[attempt.event][job] += 1
    return {
        event: {job for job, count in jobs.items() if count >= ROSTER_SHARE * totals[event]}
        for event, jobs in seen.items()
    }


class RunIndex:
    def __init__(
        self, attempts: Iterable[Attempt], files_run: dict[tuple[str, str, str, str], set[str]] | None = None
    ) -> None:
        listed = list(attempts)
        self.files_run = files_run or {}
        self.attempts = {attempt.key: attempt for attempt in listed}
        rosters = expected_rosters(listed)
        self.complete = sorted(
            (
                attempt
                for attempt in listed
                if not attempt.has_empty_job and rosters.get(attempt.event, set()) <= attempt.jobs and attempt.jobs
            ),
            key=lambda attempt: attempt.recorded_at,
        )

    def time_of(self, key: tuple[str, str], default: str) -> str:
        attempt = self.attempts.get(key)
        return attempt.recorded_at if attempt else default

    def recorded_shard(self, key: tuple[str, str], job: str, shard: str) -> bool:
        attempt = self.attempts.get(key)
        return attempt is not None and (job, shard) in attempt.jobs and (job, shard) not in attempt.empty_jobs

    def complete_runs(self) -> int:
        return len({attempt.run_id for attempt in self.complete})

    def ran_file(self, attempt: Attempt, job: str, shard: str, test_file: str) -> bool:
        files = self.files_run.get((attempt.run_id, attempt.run_attempt, job, shard))
        return files is None or not test_file or test_file in files

    def runs_with_jobs(self, jobs: set[str], test_file: str = "") -> int:
        return len(
            {
                attempt.run_id
                for attempt in self.complete
                if any(job in jobs and self.ran_file(attempt, job, shard, test_file) for job, shard in attempt.jobs)
            }
        )


@dataclass
class Evidence:
    kind: str
    run_id: str
    head_sha: str
    event: str


@dataclass
class TestScore:
    test_id: str
    score: float
    runs: int
    weighted_events: float
    evidence: list[Evidence] = field(default_factory=list)

    @property
    def event_count(self) -> int:
        return len({(item.kind, item.run_id) for item in self.evidence})


def source_file(test_id: str) -> str:
    return test_id.split("::", 1)[0]


def posterior_score(weighted_events: float, runs: int) -> float:
    return (weighted_events + PRIOR_EVENTS) / (max(runs, math.ceil(weighted_events)) + PRIOR_EVENTS + PRIOR_RUNS)


def load_results(source: Source, since: datetime) -> dict[str, list[Result]]:
    by_test: dict[str, list[Result]] = defaultdict(list)
    for row in source.rows("test_results", since):
        by_test[row["test_id"]].append(
            Result(
                run_id=row["run_id"],
                run_attempt=row.get("run_attempt", ""),
                event=row.get("event", ""),
                head_sha=row.get("head_sha", ""),
                base_sha=row.get("base_sha", ""),
                job=row.get("job", ""),
                shard=row.get("shard", ""),
                outcome=row.get("outcome", ""),
                passed_on_rerun=row.get("passed_on_rerun", "") == "true",
                recorded_at=row.get("recorded_at", ""),
            )
        )
    return by_test


def load_runs(source: Source, since: datetime) -> RunIndex:
    attempts: dict[tuple[str, str], Attempt] = {}
    for row in source.rows("test_runs", since):
        key = (row["run_id"], row.get("run_attempt", ""))
        stamp = row.get("recorded_at", "")
        attempt = attempts.get(key)
        if attempt is None:
            attempt = attempts[key] = Attempt(
                key[0],
                key[1],
                row.get("event", ""),
                row.get("head_sha", ""),
                row.get("base_sha", ""),
                stamp,
                pr_number=row.get("pr_number", ""),
            )
        attempt.recorded_at = min(attempt.recorded_at, stamp) if attempt.recorded_at else stamp
        job = (row.get("job", ""), row.get("shard", ""))
        attempt.jobs.add(job)
        ran = row.get("tests_run", "")
        if not ran.isdigit() or int(ran) == 0:
            attempt.empty_jobs.add(job)
    files_run: dict[tuple[str, str, str, str], set[str]] = defaultdict(set)
    for row in source.rows("test_files_run", since):
        key = (row["run_id"], row.get("run_attempt", ""), row.get("job", ""), row.get("shard", ""))
        files_run[key].add(row["test_file"])
    return RunIndex(attempts.values(), files_run)


def load_changed(source: Source, since: datetime) -> dict[str, set[str]]:
    changed: dict[str, set[str]] = defaultdict(set)
    for row in source.rows("changed_files", since):
        changed[row["run_id"]].add(row["file_path"])
    return changed


def evidence_for(
    test_id: str,
    results: list[Result],
    changed: dict[str, set[str]],
    index: RunIndex,
) -> list[Evidence]:
    found: list[Evidence] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, result: Result) -> None:
        key = (kind, result.run_id)
        if key not in seen:
            seen.add(key)
            found.append(Evidence(kind, result.run_id, result.head_sha, result.event))

    failures = [result for result in results if result.failed and not result.passed_on_rerun]
    failing_attempts = {result.attempt for result in failures}
    for result in results:
        if result.passed_on_rerun:
            add(RERUN_PASS, result)

    for result in failures:
        if result.head_sha and any(
            attempt.head_sha == result.head_sha and attempt.key not in failing_attempts for attempt in index.complete
        ):
            add(SAME_COMMIT_MIXED, result)

    own_file = source_file(test_id)
    for result in failures:
        files = changed.get(result.run_id)
        if not files or own_file in files:
            continue
        failed_at = index.time_of(result.attempt, result.recorded_at)
        if any(attempt.recorded_at > failed_at and attempt.key not in failing_attempts for attempt in index.complete):
            add(UNRELATED_THEN_PASS, result)
    return found


def score_tests(
    results: dict[str, list[Result]],
    changed: dict[str, set[str]],
    index: RunIndex,
) -> list[TestScore]:
    scores = []
    for test_id, rows in results.items():
        evidence = evidence_for(test_id, rows, changed, index)
        if not evidence:
            continue
        runs = index.runs_with_jobs({row.job for row in rows}, source_file(test_id))
        weighted = sum(EVENT_WEIGHTS[item.kind] for item in evidence)
        scores.append(TestScore(test_id, posterior_score(weighted, runs), runs, weighted, evidence))
    return sorted(scores, key=lambda item: (-item.score, item.test_id))


def candidates(scores: Iterable[TestScore], min_events: int, min_score: float) -> list[TestScore]:
    return [item for item in scores if item.event_count >= min_events and item.score >= min_score]


@dataclass(frozen=True)
class ModuleNames:
    top_level: set[str]
    methods: dict[str, set[str]]
    bases: dict[str, list[str | None]]
    imports: dict[str, tuple[str, str]]
    module_aliases: dict[str, str]


def base_name(node: ast.expr) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        owner = base_name(node.value)
        return f"{owner}.{node.attr}" if owner else None
    return None


def import_module(file_part: str, node: ast.ImportFrom) -> str:
    package = list(Path(file_part).parent.parts)
    if node.level:
        package = package[: len(package) - (node.level - 1)] if node.level > 1 else package
        return ".".join([*package, *(node.module.split(".") if node.module else [])])
    return node.module or ""


def defined_names(path: Path, file_part: str) -> ModuleNames | None:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return None
    top_level: set[str] = set()
    methods: dict[str, set[str]] = {}
    bases: dict[str, list[str | None]] = {}
    imports: dict[str, tuple[str, str]] = {}
    module_aliases: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            top_level.add(node.name)
            methods[node.name] = {
                child.name for child in ast.walk(node) if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef)
            }
            bases[node.name] = [
                base_name(base) for base in node.bases if not (isinstance(base, ast.Name) and base.id == "object")
            ]
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            top_level.add(node.name)
        elif isinstance(node, ast.ImportFrom):
            module = import_module(file_part, node)
            for alias in node.names:
                imports[alias.asname or alias.name] = (module, alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                local = alias.asname or alias.name.split(".", 1)[0]
                module_aliases[local] = alias.name if alias.asname else local
    return ModuleNames(top_level, methods, bases, imports, module_aliases)


def exists_in_checkout(root: Path) -> Callable[[str], bool]:
    cache: dict[str, ModuleNames | None] = {}

    def load(file_part: str) -> ModuleNames | None:
        if file_part not in cache:
            cache[file_part] = defined_names(root / file_part, file_part)
        return cache[file_part]

    def module_file(dotted: str) -> str | None:
        stem = dotted.replace(".", "/")
        for candidate in (f"{stem}.py", f"{stem}/__init__.py"):
            if (root / candidate).is_file():
                return candidate
        return None

    def outside_checkout(module: str) -> bool:
        return module.partition(".")[0] not in sys.stdlib_module_names

    def resolve(module: str, attr: str, method: str, seen: frozenset[tuple[str, str]]) -> bool:
        target = module_file(module)
        if target is None:
            return outside_checkout(module)
        return class_has(target, attr, method, seen)

    def class_has(file_part: str, class_name: str, method: str, seen: frozenset[tuple[str, str]]) -> bool:
        key = (file_part, class_name)
        if key in seen:
            return False
        names = load(file_part)
        if names is None:
            return True
        if class_name in names.methods:
            if method in names.methods[class_name]:
                return True
            return any(base_has(file_part, names, base, method, seen | {key}) for base in names.bases[class_name])
        if class_name in names.imports:
            module, attr = names.imports[class_name]
            return resolve(module, attr, method, seen | {key})
        return True

    def base_has(
        file_part: str, names: ModuleNames, base: str | None, method: str, seen: frozenset[tuple[str, str]]
    ) -> bool:
        if base is None:
            return True
        if "." not in base:
            return class_has(file_part, base, method, seen)
        owner, attr = base.rsplit(".", 1)
        first, _, rest = owner.partition(".")
        if first in names.imports:
            module, name = names.imports[first]
            prefix = f"{module}.{name}" if module else name
        else:
            prefix = names.module_aliases.get(first, first)
        return resolve(prefix + (f".{rest}" if rest else ""), attr, method, seen)

    def check(test_id: str) -> bool:
        file_part, *parts = test_id.split("[", 1)[0].split("::")
        if not (root / file_part).is_file():
            return False
        names = load(file_part)
        if names is None or not parts:
            return True
        if len(parts) == 1:
            return parts[0] in names.top_level or parts[0] in names.imports
        if parts[0] not in names.methods and parts[0] not in names.imports:
            return False
        return class_has(file_part, parts[0], parts[-1], frozenset())

    return check


def quarantined_prefixes(path: Path) -> list[str]:
    try:
        return [entry["test"] for entry in json.loads(path.read_text(encoding="utf-8"))["entries"]]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def is_quarantined(test_id: str, prefixes: Iterable[str]) -> bool:
    return any(test_id == prefix or test_id.startswith((prefix + "::", prefix + "[")) for prefix in prefixes)


def suggested_entry(item: TestScore, today: date) -> dict[str, str]:
    kinds = sorted({evidence.kind for evidence in item.evidence})
    return {
        "test": item.test_id,
        "reason": f"flakiness score {item.score:.3f}: {item.event_count} flaky events in {item.runs} runs ({', '.join(kinds)})",
        "added": today.isoformat(),
        "expires": (today + timedelta(days=QUARANTINE_DAYS)).isoformat(),
        "issue": "",
    }


def build_report(
    scores: list[TestScore],
    quarantine: list[str],
    window_days: int,
    min_events: int,
    min_score: float,
    top: int,
    today: date,
    exists: Callable[[str], bool] = lambda test_id: True,
) -> dict:
    scored = candidates(scores, min_events, min_score)
    flaky = [item for item in scored if exists(item.test_id)]
    retired = [item.test_id for item in scored if not exists(item.test_id)]
    fresh = [item for item in flaky if not is_quarantined(item.test_id, quarantine)]
    return {
        "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_days": window_days,
        "thresholds": {"min_events": min_events, "min_score": min_score},
        "tests_with_evidence": len(scores),
        "flaky_candidates": len(flaky),
        "retired": retired,
        "already_quarantined": [item.test_id for item in flaky if is_quarantined(item.test_id, quarantine)],
        "top": [
            {
                "test_id": item.test_id,
                "score": round(item.score, 4),
                "runs": item.runs,
                "weighted_events": item.weighted_events,
                "evidence": [vars(evidence) for evidence in item.evidence],
            }
            for item in fresh[:top]
        ],
        "flaky_test_ids": [item.test_id for item in flaky],
        "suggested_quarantine": [suggested_entry(item, today) for item in fresh[:top]],
        "rerun_passes": [
            {
                "test_id": item.test_id,
                "score": round(item.score, 4),
                "runs": item.runs,
                "run_ids": sorted({evidence.run_id for evidence in item.evidence if evidence.kind == RERUN_PASS}),
                "entry": suggested_entry(item, today),
            }
            for item in scores
            if exists(item.test_id)
            and not is_quarantined(item.test_id, quarantine)
            and any(evidence.kind == RERUN_PASS for evidence in item.evidence)
        ],
    }


def render_markdown(report: dict) -> str:
    lines = [
        f"### Flaky test candidates, last {report['window_days']} days",
        "",
        (
            f"{report['flaky_candidates']} candidates ({report['tests_with_evidence']} tests with any flaky "
            f"evidence); thresholds: at least {report['thresholds']['min_events']} events and a score of "
            f"{report['thresholds']['min_score']}."
        ),
        "",
    ]
    if report["top"]:
        lines += ["| Score | Test | Runs | Evidence (kind: run ids) |", "| --- | --- | --- | --- |"]
        for item in report["top"]:
            grouped: dict[str, list[str]] = defaultdict(list)
            for evidence in item["evidence"]:
                grouped[evidence["kind"]].append(evidence["run_id"])
            shown = "; ".join(f"{kind}: {', '.join(ids[:5])}" for kind, ids in sorted(grouped.items()))
            lines.append(f"| {item['score']:.3f} | `{item['test_id']}` | {item['runs']} | {shown} |")
    else:
        lines.append("No test passes the thresholds.")
    if report.get("retired"):
        lines += ["", f"Not in this checkout any more, so not suggested: {len(report['retired'])}."]
        lines += [f"- `{test_id}`" for test_id in report["retired"]]
    if report["already_quarantined"]:
        lines += ["", f"Already quarantined: {len(report['already_quarantined'])}."]
    if report["suggested_quarantine"]:
        lines += [
            "",
            "Suggested `tests/quarantine.json` entries (open an issue first and fill in `issue`; this report never edits the file):",
            "",
            "```json",
            json.dumps(report["suggested_quarantine"], indent=2),
            "```",
        ]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score tests by how likely their failures are flaky.")
    parser.add_argument("--days", type=int, default=DEFAULT_WINDOW_DAYS)
    parser.add_argument("--top", type=int, default=DEFAULT_TOP)
    parser.add_argument("--min-events", type=int, default=DEFAULT_MIN_EVENTS)
    parser.add_argument("--min-score", type=float, default=DEFAULT_MIN_SCORE)
    parser.add_argument("--quarantine", type=Path, default=REPO / "tests" / "quarantine.json")
    parser.add_argument(
        "--repo", type=Path, default=REPO, help="checkout whose test files decide which tests still exist"
    )
    parser.add_argument("--from-dir", type=Path, help="read <table>.csv exports from this directory instead of Keboola")
    parser.add_argument("--json", type=Path, default=Path("flakiness-report.json"))
    parser.add_argument("--markdown", type=Path, default=Path("flakiness-report.md"))
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args(argv)
    source = open_source(args.from_dir, args.timeout)
    if source is None:
        return 0
    since = window_start(args.days)
    results = load_results(source, since)
    scores = score_tests(results, load_changed(source, since), load_runs(source, since))
    report = build_report(
        scores,
        quarantined_prefixes(args.quarantine),
        args.days,
        args.min_events,
        args.min_score,
        args.top,
        datetime.now(UTC).date(),
        exists_in_checkout(args.repo),
    )
    args.json.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    args.markdown.write_text(render_markdown(report), encoding="utf-8")
    print(f"{len(results)} tests read, {report['flaky_candidates']} flaky candidates, report in {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
