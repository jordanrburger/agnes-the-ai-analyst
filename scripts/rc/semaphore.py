#!/usr/bin/env python3

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

EXIT_OK = 0
EXIT_UNREADABLE = 2

RED = "RED"
AMBER = "AMBER"
GREEN = "GREEN"
TELEMETRY_STATUS = {GREEN: "info", AMBER: "warning", RED: "error"}
SLACK_EMOJI = {GREEN: "🟢", AMBER: "🟠", RED: "🔴"}
DIGEST_PREFIX = "sha256:"
SHORT_HASH = 12
RUN_TITLE = {"release": "Release regression", "daily": "Daily regression"}

CLASS_REGRESSION = "product regression"
CLASS_IN_PRODUCTION = "already in production"
CLASS_NOT_COMPARED = "not compared"

REASON_NO_BASELINE = "no baseline result"
REASON_CHANGED = "test file differs between the baseline and candidate test commits"
REASON_SKIPPED = "skipped on the baseline"
REASON_ABSENT = "not run on the baseline"
REASON_SHARED = "shared test code differs between the baseline and candidate test commits"
REASON_KNOWN_PASSES_ON_BASELINE = "a known issue, but it passes on the baseline"
REASON_OUTSIDE_KNOWN_ISSUE = "fails outside its known issue; the baseline failed only the known way"
REASON_KNOWN_WAY_ON_RERUN = "failed outside its known issue once, failed only the known way on the re-run"
NO_BASELINE_VERDICT = (
    "Without a baseline the run can be no better than AMBER, and the last green digest stays where it was."
)

TESTS_PREFIX = "tests/remote/"
TEST_MODULE_PREFIX = "test_"
TEST_MODULE_SUFFIX = ".py"
KNOWN_ISSUES_FILE = "tests/remote/known_issues.yaml"
DOMAINS_FILE = "tests/remote/domains.yaml"
NOT_TEST_CODE = (KNOWN_ISSUES_FILE, DOMAINS_FILE)
FINISHED_JOB_RESULTS = ("success", "failure")
PYTEST_FINISHED = ("0", "1")
PYTEST_EXIT = {"2": "interrupted", "3": "internal error", "4": "usage error", "5": "no tests collected"}
STAGES = (
    ("config", "the check of the inputs and the configuration"),
    ("version_check", "the check that rc-qa runs the candidate"),
    ("install", "installing the suite"),
)

JUNIT = "junit.xml"
OUTCOME = "outcome.json"
VERSION = "version.json"
TEST_COMMIT = "test-commit.txt"
KNOWN = "known_issues.yaml"


def _load(name: str, filename: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(filename))
    if spec is None or spec.loader is None:
        raise ImportError(f"{filename} not found next to semaphore.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


summ = _load("rc_semaphore_summarize_junit", "summarize_junit.py")
slack = _load("rc_semaphore_slack_message", "slack_message.py")
shards_mod = _load("rc_semaphore_shards", "shards.py")


@dataclass(frozen=True)
class Failure:
    node_id: str
    message: str
    cls: str
    reason: str = ""


@dataclass
class Verdict:
    colour: str
    failures: list[Failure] = field(default_factory=list)
    known_failing: list[tuple[str, str, str]] = field(default_factory=list)
    known_passing: list[tuple[str, str]] = field(default_factory=list)
    passed: int = 0
    total: int = 0
    skipped: int = 0
    unfinished: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def of(self, cls: str) -> list[Failure]:
        return [failure for failure in self.failures if failure.cls == cls]


@dataclass(frozen=True)
class Candidate:
    tag: str
    digest: str
    commit: str
    run_url: str
    commit_url: str = ""
    kind: str = "release"


@dataclass(frozen=True)
class Baseline:
    cases: list[Any] | None
    run_url: str
    test_commit: str
    build_tag: str
    changed: frozenset[str]

    @property
    def changed_modules(self) -> list[str]:
        return sorted(path for path in self.changed if is_test_module(path))

    @property
    def shared_changes(self) -> list[str]:
        return sorted(path for path in self.changed if is_shared_test_code(path))


def _intermittent(known: dict[str, Any], node_id: str) -> bool:
    return bool(getattr(known.get(node_id), "intermittent", False))


def test_file(node_id: str) -> str:
    return TESTS_PREFIX + node_id.split("::", 1)[0]


def is_test_module(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return path.startswith(TESTS_PREFIX) and name.startswith(TEST_MODULE_PREFIX) and name.endswith(TEST_MODULE_SUFFIX)


def is_shared_test_code(path: str) -> bool:
    return path.startswith(TESTS_PREFIX) and not is_test_module(path) and path not in NOT_TEST_CODE


def unfinished_step(tests_result: str, outcome: dict[str, str] | None) -> str | None:
    if outcome is None:
        return f"tests: the job ended '{tests_result}' before it recorded what it did"
    for key, what in STAGES:
        value = outcome.get(key, "")
        if value != "success":
            return f"tests: {what} did not pass ({value or 'not reached'})"
    code = outcome.get("pytest_exit", "")
    if code == "":
        return "tests: tests/remote did not finish (stopped at its timeout, or cancelled)"
    if code not in PYTEST_FINISHED:
        return f"tests: tests/remote ended with pytest exit code {code} ({PYTEST_EXIT.get(code, 'unknown')})"
    scan = outcome.get("scan", "")
    if scan == "leaked":
        return "tests: the junit report matched the secret scanner, so its results are withheld"
    if scan != "clean":
        return "tests: tests/remote wrote no junit report"
    if tests_result not in FINISHED_JOB_RESULTS:
        return f"tests: the job ended '{tests_result}'"
    return None


def classify(
    cases: Sequence[Any] | None,
    known: dict[str, Any],
    baseline: Baseline | None,
    unfinished: Sequence[str],
) -> Verdict:
    verdict = Verdict(colour=GREEN, unfinished=list(unfinished))
    if cases is None:
        verdict.colour = RED if verdict.unfinished else AMBER
        return verdict
    summary = summ.summarize(cases, known)
    verdict.passed, verdict.total = summary.passed, summary.total
    verdict.skipped = sum(summary.skipped.values())
    compared = baseline is not None and baseline.cases is not None
    outcomes = summ.baseline_outcomes(baseline.cases) if compared else {}
    for case in summary.new_failures:
        if not compared:
            verdict.failures.append(Failure(case.node_id, case.message, CLASS_NOT_COMPARED, REASON_NO_BASELINE))
        elif test_file(case.node_id) in baseline.changed:
            verdict.failures.append(Failure(case.node_id, case.message, CLASS_NOT_COMPARED, REASON_CHANGED))
        elif baseline.shared_changes:
            verdict.failures.append(Failure(case.node_id, case.message, CLASS_NOT_COMPARED, REASON_SHARED))
        else:
            outcome = outcomes.get(case.node_id, summ.BASELINE_ABSENT)
            if outcome == "passed":
                verdict.failures.append(Failure(case.node_id, case.message, CLASS_REGRESSION))
            elif outcome == "xfailed" and case.node_id in known and KNOWN_ISSUES_FILE not in baseline.changed:
                verdict.failures.append(
                    Failure(case.node_id, case.message, CLASS_REGRESSION, REASON_OUTSIDE_KNOWN_ISSUE)
                )
            elif outcome in summ.BASELINE_FAILING:
                verdict.failures.append(Failure(case.node_id, case.message, CLASS_IN_PRODUCTION))
            elif outcome == "skipped":
                verdict.failures.append(Failure(case.node_id, case.message, CLASS_NOT_COMPARED, REASON_SKIPPED))
            else:
                verdict.failures.append(Failure(case.node_id, case.message, CLASS_NOT_COMPARED, REASON_ABSENT))
    for case, label in summary.known_failing:
        outcome = outcomes.get(case.node_id, summ.BASELINE_ABSENT)
        comparable = (
            baseline is not None
            and baseline.cases is not None
            and test_file(case.node_id) not in baseline.changed
            and not baseline.shared_changes
        )
        if comparable and outcome == "passed" and not _intermittent(known, case.node_id):
            verdict.failures.append(Failure(case.node_id, label, CLASS_REGRESSION, REASON_KNOWN_PASSES_ON_BASELINE))
            continue
        baseline_word = summ.baseline_label(outcome, _intermittent(known, case.node_id)) if outcomes else "no baseline"
        verdict.known_failing.append((case.node_id, label, baseline_word))
    verdict.known_passing = [(case.node_id, entry.label) for case, entry in summary.known_passing]
    if verdict.of(CLASS_REGRESSION) or verdict.unfinished:
        verdict.colour = RED
    elif verdict.failures or verdict.known_passing or not compared:
        verdict.colour = AMBER
    return verdict


def next_last_green(colour: str, candidate: Candidate, previous: dict[str, Any] | None) -> dict[str, Any] | None:
    if colour == GREEN:
        return {
            "tag": candidate.tag,
            "digest": candidate.digest,
            "commit": candidate.commit,
            "run_url": candidate.run_url,
        }
    return previous


def _capped(items: list[str], limit: int, more: str) -> list[str]:
    shown = items[:limit]
    if len(items) > limit:
        shown.append(more.format(n=len(items) - limit))
    return shown


def _failure_line(failure: Failure, limit: int) -> str:
    message = summ.one_line(failure.message, limit)
    reason = f" ({failure.reason})" if failure.reason else ""
    return f"- `{summ.clean(failure.node_id)}`{reason}" + (f": {message}" if message else "")


def _baseline_line(baseline: Baseline | None) -> str:
    if baseline is None:
        return f"Baseline: no successful baseline run; no failure is compared with it. {NO_BASELINE_VERDICT}"
    if baseline.cases is None:
        return (
            f"Baseline: the run {baseline.run_url} left no junit report; no failure is compared with it. "
            f"{NO_BASELINE_VERDICT}"
        )
    return (
        f"Baseline: {summ.clean(baseline.build_tag or 'unknown build')}, test commit "
        f"`{summ.clean(baseline.test_commit[:12] or 'unknown')}` ({summ.clean(baseline.run_url)}); "
        f"{len(baseline.changed_modules)} test files differ from the candidate's, and their failures are not compared."
        + _shared_line(baseline)
    )


def _shared_line(baseline: Baseline) -> str:
    shared = baseline.shared_changes
    if not shared:
        return ""
    return (
        f" Shared test code differs too ({len(shared)} files, first `{summ.clean(shared[0])}`), "
        "so no failure is compared with the baseline."
    )


def render_summary(
    verdict: Verdict,
    candidate: Candidate,
    baseline: Baseline | None,
    last_green: dict[str, Any] | None,
    *,
    max_items: int,
    max_message_chars: int,
) -> str:
    more = "- … and {n} more (see the junit artifact)"
    lines = [
        f"## RC acceptance {summ.clean(candidate.tag)}: {verdict.colour}",
        "",
        (
            f"Candidate `{summ.clean(candidate.tag)}` · digest `{summ.clean(candidate.digest)}` · "
            f"commit `{summ.clean(candidate.commit[:12])}`"
        ),
        _baseline_line(baseline),
        f"Tests: {verdict.passed}/{verdict.total} passed, {verdict.skipped} skipped.",
        "",
    ]
    if verdict.unfinished:
        lines += ["**Did not finish:**", "", *[f"- {summ.clean(step)}" for step in verdict.unfinished], ""]
    for cls, colour in ((CLASS_REGRESSION, RED), (CLASS_IN_PRODUCTION, AMBER), (CLASS_NOT_COMPARED, AMBER)):
        found = verdict.of(cls)
        lines += [f"**{cls.capitalize()} ({colour}): {len(found)}**", ""]
        if found:
            lines += [*_capped([_failure_line(f, max_message_chars) for f in found], max_items, more), ""]
    lines += [f"<details><summary><b>Known issues still failing: {len(verdict.known_failing)}</b></summary>", ""]
    if verdict.known_failing:
        items = [
            f"- `{summ.clean(nid)}` → {summ.one_line(label, max_message_chars)} · {baseline_word}"
            for nid, label, baseline_word in verdict.known_failing
        ]
        lines += [*_capped(items, max_items, more), ""]
    lines += [
        "</details>",
        "",
        f"**Known issues now passing (AMBER, remove them from known_issues.yaml): {len(verdict.known_passing)}**",
        "",
    ]
    if verdict.known_passing:
        items = [f"- `{summ.clean(nid)}` → {summ.clean(label)}" for nid, label in verdict.known_passing]
        lines += [*_capped(items, max_items, more), ""]
    if last_green:
        lines.append(
            f"Last green: `{summ.clean(str(last_green.get('tag', '')))}` "
            f"(`{summ.clean(str(last_green.get('digest', '')))}`)."
        )
    else:
        lines.append("Last green: none recorded yet.")
    lines += [*[summ.clean(note) for note in verdict.notes], f"Run: {summ.clean(candidate.run_url)}"]
    return summ.scanner.redact("\n".join(lines)) + "\n"


def _slack_text(text: str) -> str:
    return slack.escape(summ.scanner.redact(text))


def short_digest(digest: str) -> str:
    if digest.startswith(DIGEST_PREFIX):
        return DIGEST_PREFIX + digest[len(DIGEST_PREFIX) :][:SHORT_HASH]
    return digest[:SHORT_HASH]


def render_slack(
    verdict: Verdict,
    candidate: Candidate,
    baseline: Baseline | None,
    *,
    max_items: int,
    colours: Mapping[str, str],
) -> dict[str, Any]:
    headline = _slack_text(f"{SLACK_EMOJI[verdict.colour]} RC acceptance {candidate.tag}: {verdict.colour}")
    fields = [
        slack.field("Status", f"*{_slack_text(verdict.colour)}*"),
        slack.field("Candidate", f"`{_slack_text(candidate.tag)}`"),
        slack.field("Digest", f"`{_slack_text(short_digest(candidate.digest))}`"),
        slack.field("Commit", slack.link(candidate.commit_url, candidate.commit[:SHORT_HASH])),
        slack.field("Tests", _slack_text(f"{verdict.passed}/{verdict.total} passed")),
        slack.field("Regressions", str(len(verdict.of(CLASS_REGRESSION)))),
        slack.field("In production", str(len(verdict.of(CLASS_IN_PRODUCTION)))),
        slack.field("Not compared", str(len(verdict.of(CLASS_NOT_COMPARED)))),
        slack.field("Known", str(len(verdict.known_failing))),
        slack.field("Known now passing", str(len(verdict.known_passing))),
    ]
    sections: list[str] = []
    if baseline is None or baseline.cases is None:
        sections.append(
            _slack_text(f"No baseline result: no failure was compared with the baseline. {NO_BASELINE_VERDICT}")
        )
    if verdict.unfinished:
        sections.append("*Did not finish*\n" + "\n".join(f"• {_slack_text(step)}" for step in verdict.unfinished))
    for cls in (CLASS_REGRESSION, CLASS_IN_PRODUCTION, CLASS_NOT_COMPARED):
        found = verdict.of(cls)
        if found:
            items = [
                f"• `{_slack_text(f.node_id)}`" + (f" ({_slack_text(f.reason)})" if f.reason else "") for f in found
            ]
            sections.append(
                f"*{_slack_text(cls.capitalize())}*\n" + "\n".join(_capped(items, max_items, "• … and {n} more"))
            )
    if verdict.known_passing:
        items = [f"• `{_slack_text(nid)}` ({_slack_text(label)})" for nid, label in verdict.known_passing]
        sections.append(
            "*Known issues now passing: remove them from known_issues.yaml*\n"
            + "\n".join(_capped(items, max_items, "• … and {n} more"))
        )
    sections.append(slack.link(candidate.run_url, "RC acceptance run"))
    return slack.message(headline, sections, colour=colours[verdict.colour], fields=fields)


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise summ.InputError(f"{path}: unreadable ({type(exc).__name__})") from exc
    if not isinstance(data, dict):
        raise summ.InputError(f"{path}: must be a JSON object")
    return data


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def load_baseline(directory: Path | None, run_url: str, changed_files: Path | None) -> Baseline | None:
    if directory is None:
        return None
    if changed_files is None:
        raise summ.InputError("--baseline-dir needs --changed-files")
    try:
        changed = frozenset(
            line.strip() for line in changed_files.read_text(encoding="utf-8").splitlines() if line.strip()
        )
    except OSError as exc:
        raise summ.InputError(f"{changed_files}: unreadable ({type(exc).__name__})") from exc
    junit = directory / JUNIT
    version = _read_json(directory / VERSION) or {}
    return Baseline(
        cases=summ.parse_junit(junit) if junit.is_file() else None,
        run_url=run_url,
        test_commit=_read_text(directory / TEST_COMMIT),
        build_tag=str(version.get("build_tag", "")),
        changed=changed,
    )


def evaluate(
    candidate: Candidate,
    *,
    tests_result: str,
    tests_dir: Path,
    baseline: Baseline | None,
) -> Verdict:
    outcome = _read_json(tests_dir / OUTCOME)
    unfinished = [step for step in [unfinished_step(tests_result, outcome)] if step]
    notes: list[str] = []
    known_path = tests_dir / KNOWN
    known: dict[str, Any] = {}
    if known_path.is_file():
        try:
            known = summ.load_known(known_path)
        except summ.InputError as exc:
            unfinished.append(summ.scanner.redact(f"tests: known_issues.yaml is invalid and was ignored ({exc})"))
    else:
        notes.append("known_issues.yaml was not in the tests artifact: every failure counts as new.")
    cases = None
    junit = tests_dir / JUNIT
    if junit.is_file():
        try:
            cases = summ.parse_junit(junit)
        except summ.InputError as exc:
            unfinished.append(f"tests: the junit report is unreadable ({exc})")
    elif not unfinished:
        unfinished.append("tests: the junit report is missing from the tests artifact")
    verdict = classify(cases, known, baseline, unfinished)
    verdict.notes = notes
    return verdict


def _write_output(values: dict[str, str]) -> None:
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with Path(path).open("a", encoding="utf-8") as handle:
            handle.writelines(f"{key}={value}\n" for key, value in values.items())


NO_VERDICT = "NO_VERDICT"
FINAL_TELEMETRY_STATUS = {GREEN: "info", AMBER: "warning", RED: "error", NO_VERDICT: "error"}
FINAL_EMOJI = {GREEN: "🟢", AMBER: "🟠", RED: "🔴", NO_VERDICT: "⚪"}
INSTANCES = ("candidate", "baseline")
SHARD_FINISHED_SCAN = ("clean", "redacted")

FLAKY = "flaky"
UPGRADE = "upgrade"
REGRESSION = "regression"
PRE_EXISTING = "pre_existing"
NEW_COVERAGE = "new_coverage"
KNOWN_NOW_PASSING = "known_now_passing"
FINDING_ORDER = (UPGRADE, REGRESSION, PRE_EXISTING, NEW_COVERAGE, KNOWN_NOW_PASSING, FLAKY)
FINDING_TITLE = {
    UPGRADE: "Upgrade (RED)",
    REGRESSION: "Regression (RED)",
    PRE_EXISTING: "Pre-existing (AMBER)",
    NEW_COVERAGE: "New coverage (AMBER)",
    KNOWN_NOW_PASSING: "Known issues now passing (AMBER, remove them from known_issues.yaml)",
    FLAKY: "Flaky (listed, does not change the colour)",
}

S0, S1, S2, S3, S4 = "S0", "S1", "S2", "S3", "S4"
READINESS = "s0/readiness.json"
COMPARE = "s1/compare.json"
UPGRADE_RECORD = "s2/upgrade.json"
UPGRADE_NOT_ENABLED_NOTE = "The upgrade check is not enabled in this run: no upgrade verdict."
BASELINE_UNFINISHED_NOTE = (
    "Only the baseline left a shard unfinished: the candidate's failures were classified by the baseline re-runs, "
    "any known issue in that shard could not be checked against the baseline, so the run is at most AMBER."
)
PREV_NODES = "prev_release_nodes.txt"
L2_CULPRITS = "l2-culprits.json"
RERUN_DIR = "s4/rerun"
SUITE_DIR = "s3"


@dataclass
class Finding:
    cls: str
    key: str
    node_ids: list[str] = field(default_factory=list)
    variants: list[str] = field(default_factory=list)
    message: str = ""
    reason: str = ""
    culprit: dict[str, Any] | None = None


@dataclass
class FinalVerdict:
    verdict: str
    stage_unfinished: str = ""
    unfinished: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    known_failing: list[tuple[str, str]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def of(self, cls: str) -> list[Finding]:
        return [finding for finding in self.findings if finding.cls == cls]


def _stage_order(unfinished: list[tuple[str, str]]) -> list[tuple[str, str]]:
    ordered = sorted(unfinished, key=lambda item: item[0])
    return [item for item in ordered if item[0] == ordered[0][0]]


def _no_verdict(unfinished: list[tuple[str, str]], counts: dict[str, int], notes: list[str]) -> FinalVerdict:
    ordered = _stage_order(unfinished)
    return FinalVerdict(
        NO_VERDICT,
        stage_unfinished=ordered[0][0],
        unfinished=[f"{stage}: {detail}" for stage, detail in ordered],
        counts=counts,
        notes=notes,
    )


def shard_unfinished(outcome: dict[str, Any] | None) -> str | None:
    if outcome is None:
        return "the shard recorded no outcome"
    for key in ("config", "install"):
        value = str(outcome.get(key, "success"))
        if value != "success":
            return f"{key} did not pass ({value})"
    code = str(outcome.get("pytest_exit", ""))
    if code == "":
        return "the shard did not finish (stopped at its timeout, or cancelled)"
    if code not in PYTEST_FINISHED:
        return f"pytest ended with exit code {code} ({PYTEST_EXIT.get(code, 'unknown')})"
    scan = str(outcome.get("scan", ""))
    if scan not in SHARD_FINISHED_SCAN:
        return (
            "the junit report was withheld by the secret scan"
            if scan == "leaked"
            else "the shard wrote no junit report"
        )
    return None


def _read_known(stages_dir: Path, unfinished: list[tuple[str, str]]) -> tuple[dict[str, Any], list[str]]:
    path = stages_dir / KNOWN
    if not path.is_file():
        return {}, ["known_issues.yaml was not in the stages directory: every failure counts as new."]
    try:
        return summ.load_known(path), []
    except summ.InputError as exc:
        unfinished.append((S3, summ.scanner.redact(f"known_issues.yaml is invalid ({exc})")))
        return {}, []


def _read_prev_nodes(stages_dir: Path, unfinished: list[tuple[str, str]]) -> frozenset[str]:
    text = _read_text(stages_dir / PREV_NODES)
    nodes = frozenset(
        line.strip().removeprefix(TESTS_PREFIX) for line in text.splitlines() if "::" in line and line.strip()
    )
    if not nodes:
        unfinished.append((S0, f"{PREV_NODES} is missing or lists no test of the previous release"))
    return nodes


def _check_s0(stages_dir: Path, unfinished: list[tuple[str, str]]) -> None:
    readiness = _read_json(stages_dir / READINESS)
    if readiness is None:
        unfinished.append((S0, "no readiness record"))
    elif readiness.get("ok") is not True:
        unfinished.append((S0, f"not ready: {summ.clean(str(readiness.get('detail') or 'no reason recorded'))}"))


def _check_s1(stages_dir: Path, unfinished: list[tuple[str, str]]) -> None:
    compare = _read_json(stages_dir / COMPARE)
    if compare is None:
        unfinished.append((S1, "no fingerprint comparison of the two instances"))
    elif compare.get("equal") is not True:
        differing = ", ".join(summ.clean(str(key)) for key in compare.get("differing") or []) or "unknown keys"
        unfinished.append((S1, f"the instances are not in the same configuration ({differing})"))


def _read_s2(stages_dir: Path, unfinished: list[tuple[str, str]]) -> list[Finding]:
    record = _read_json(stages_dir / UPGRADE_RECORD)
    if record is None:
        unfinished.append((S2, "no upgrade record"))
        return []
    findings: list[Finding] = []
    for check in record.get("checks") or []:
        if isinstance(check, dict) and check.get("ok") is not True:
            name = summ.clean(str(check.get("name") or "unnamed check"))
            findings.append(
                Finding(UPGRADE, f"upgrade:{name}", [], message=summ.one_line(str(check.get("detail") or ""), 200))
            )
    junit_name = record.get("junit")
    junit = stages_dir / "s2" / junit_name if isinstance(junit_name, str) and junit_name else None
    if junit is not None and not junit.is_file():
        unfinished.append((S2, "the upgrade record names a junit report that is missing"))
    elif junit is not None:
        try:
            findings += [
                Finding(UPGRADE, case.node_id, [case.node_id], message=case.message)
                for case in summ.parse_junit(junit)
                if case.outcome == "failed"
            ]
        except summ.InputError as exc:
            unfinished.append((S2, f"the upgrade junit is unreadable ({exc})"))
    if record.get("ok") is not True and not findings:
        findings.append(Finding(UPGRADE, "upgrade", [], message="the upgrade check failed"))
    return findings


def shard_problem(directory: Path) -> tuple[str | None, list[Any]]:
    try:
        outcome = _read_json(directory / OUTCOME)
    except summ.InputError as exc:
        return str(exc), []
    problem = shard_unfinished(outcome)
    if problem is None and not (directory / JUNIT).is_file():
        problem = "the junit report is missing"
    if problem is not None:
        return problem, []
    try:
        parsed = summ.parse_junit(directory / JUNIT)
    except summ.InputError as exc:
        return f"the junit report is unreadable ({exc})", []
    if not parsed:
        return "the junit report holds no tests", []
    if all(case.outcome == "skipped" for case in parsed):
        return "every test was skipped", []
    return None, parsed


def _read_instance_shards(
    stages_dir: Path, instance: str, shards: Sequence[str], unfinished: list[tuple[str, str]]
) -> list[Any]:
    cases: list[Any] = []
    for shard in shards:
        problem, parsed = shard_problem(stages_dir / SUITE_DIR / instance / shard)
        if problem is not None:
            unfinished.append((S3, f"{instance}/{shard}: {problem}"))
            continue
        cases.extend(parsed)
    return cases


def _read_reruns(stages_dir: Path, unfinished: list[tuple[str, str]]) -> dict[str, dict[str, list[str]]]:
    reruns: dict[str, dict[str, list[str]]] = {}
    for instance in INSTANCES:
        paths = sorted((stages_dir / RERUN_DIR / instance).glob(f"*/{JUNIT}"))
        cases = []
        for path in paths:
            try:
                cases.extend(summ.parse_junit(path))
            except summ.InputError as exc:
                unfinished.append((S4, f"{instance}/{path.parent.name}: the re-run report is unreadable ({exc})"))
        reruns[instance] = summ.outcomes_by_node(cases)
    return reruns


def _classify_failure(
    case: Any,
    *,
    known: dict[str, Any],
    prev_nodes: frozenset[str],
    baseline_first: dict[str, str],
    reruns: dict[str, dict[str, list[str]]],
) -> tuple[str, str]:
    nid = case.node_id
    candidate_runs = reruns["candidate"].get(nid, [])
    if "passed" in candidate_runs:
        return FLAKY, "failed once, passed on the re-run"
    baseline = [*([baseline_first[nid]] if nid in baseline_first else []), *reruns["baseline"].get(nid, [])]
    ran = [outcome for outcome in baseline if outcome in summ.BASELINE_RAN]
    baseline_passed = bool(ran) and all(outcome == "passed" for outcome in ran)
    if nid in known and candidate_runs and all(outcome == "xfailed" for outcome in candidate_runs):
        if baseline_passed and not _intermittent(known, nid):
            return REGRESSION, REASON_KNOWN_PASSES_ON_BASELINE
        return FLAKY, REASON_KNOWN_WAY_ON_RERUN
    if ran and not baseline_passed and nid in known and "failed" not in baseline:
        return REGRESSION, REASON_OUTSIDE_KNOWN_ISSUE
    if nid not in prev_nodes and not baseline_passed:
        return NEW_COVERAGE, "the test is not in the previous release"
    if not ran:
        return NEW_COVERAGE, "not run on the baseline"
    if baseline_passed:
        return REGRESSION, ""
    return PRE_EXISTING, ""


def _group(raw: Sequence[tuple[str, Any, str]], culprits: dict[str, Any]) -> list[Finding]:
    grouped: dict[tuple[str, str], Finding] = {}
    for cls, case, reason in raw:
        key, variant = summ.group_key(case.node_id)
        finding = grouped.setdefault(
            (cls, key), Finding(cls, key, message=summ.one_line(case.message, 240), reason=reason)
        )
        finding.node_ids.append(case.node_id)
        if variant:
            finding.variants.append(variant)
        culprit = culprits.get(case.node_id)
        if finding.culprit is None and isinstance(culprit, dict):
            finding.culprit = {k: str(culprit[k]) for k in ("pr", "sha", "url") if k in culprit}
    return list(grouped.values())


def final_verdict(stages_dir: Path, *, expected_shards: Sequence[str], upgrade_enabled: bool = True) -> FinalVerdict:
    unfinished: list[tuple[str, str]] = []
    _check_s0(stages_dir, unfinished)
    if unfinished:
        return _no_verdict(unfinished, {}, [])
    _check_s1(stages_dir, unfinished)
    upgrade_findings = _read_s2(stages_dir, unfinished) if upgrade_enabled else []
    known, notes = _read_known(stages_dir, unfinished)
    if not upgrade_enabled:
        notes = [*notes, UPGRADE_NOT_ENABLED_NOTE]
    prev_nodes = _read_prev_nodes(stages_dir, unfinished)
    candidate_cases = _read_instance_shards(stages_dir, "candidate", expected_shards, unfinished)
    baseline_unfinished: list[tuple[str, str]] = []
    baseline_cases = _read_instance_shards(stages_dir, "baseline", expected_shards, baseline_unfinished)
    if unfinished:
        unfinished += baseline_unfinished
    baseline_steps = [f"{stage}: {detail}" for stage, detail in baseline_unfinished]
    summary = summ.summarize(candidate_cases, known)
    counts = {
        "regression": 0,
        "upgrade": 0,
        "pre_existing": 0,
        "known": len(summary.known_failing),
        "flaky": 0,
        "new_coverage": 0,
        "known_now_passing": len(summary.known_passing),
        "passed": summary.passed,
        "total": summary.total,
    }
    reruns: dict[str, dict[str, list[str]]] = {"candidate": {}, "baseline": {}}
    if summary.new_failures and not unfinished:
        reruns = _read_reruns(stages_dir, unfinished)
        if unfinished:
            final = _no_verdict(unfinished, counts, notes)
            final.unfinished += baseline_steps
            return final
    if unfinished:
        return _no_verdict(unfinished, counts, notes)
    culprits = _read_json(stages_dir / L2_CULPRITS) or {}
    baseline_first = summ.baseline_outcomes(baseline_cases)
    raw: list[tuple[str, Any, str]] = []
    for case in summary.new_failures:
        missing = [
            instance
            for instance in INSTANCES
            if not reruns[instance].get(case.node_id)
            and not (instance == "baseline" and baseline_first.get(case.node_id) == "failed")
        ]
        if missing:
            return FinalVerdict(
                NO_VERDICT,
                stage_unfinished=S4,
                unfinished=[
                    f"{S4}: the {missing[0]} re-run report has no result for {summ.clean(case.node_id)}",
                    *baseline_steps,
                ],
                counts=counts,
                notes=notes,
            )
        cls, reason = _classify_failure(
            case, known=known, prev_nodes=prev_nodes, baseline_first=baseline_first, reruns=reruns
        )
        raw.append((cls, case, reason))
    known_failing: list[tuple[str, str]] = []
    for case, label in summary.known_failing:
        if baseline_first.get(case.node_id) == "passed" and not _intermittent(known, case.node_id):
            raw.append((REGRESSION, case, REASON_KNOWN_PASSES_ON_BASELINE))
        else:
            known_failing.append((case.node_id, label))
    counts["known"] = len(known_failing)
    raw += [(KNOWN_NOW_PASSING, case, entry.label) for case, entry in summary.known_passing]
    findings = [*upgrade_findings, *_group(raw, culprits)]
    findings.sort(key=lambda finding: FINDING_ORDER.index(finding.cls))
    for finding in findings:
        if finding.cls != KNOWN_NOW_PASSING:
            counts[finding.cls] += len(finding.node_ids) or 1
    classes = {finding.cls for finding in findings}
    if classes & {REGRESSION, UPGRADE}:
        colour = RED
    elif classes & {PRE_EXISTING, NEW_COVERAGE, KNOWN_NOW_PASSING} or baseline_unfinished:
        colour = AMBER
    else:
        colour = GREEN
    return FinalVerdict(
        colour,
        unfinished=baseline_steps,
        counts=counts,
        findings=findings,
        known_failing=known_failing,
        notes=[*notes, BASELINE_UNFINISHED_NOTE] if baseline_steps else notes,
    )


def _finding_line(finding: Finding, limit: int) -> str:
    variants = f" ({', '.join(sorted(set(finding.variants)))})" if finding.variants else ""
    reason = f" ({finding.reason})" if finding.reason and finding.cls != KNOWN_NOW_PASSING else ""
    message = summ.one_line(finding.message, limit)
    culprit = ""
    if finding.culprit:
        culprit = f" · culprit {summ.clean(finding.culprit.get('pr', ''))} {summ.clean(finding.culprit.get('url', ''))}"
    return f"- `{summ.clean(finding.key)}`{variants}{reason}" + (f": {message}" if message else "") + culprit.rstrip()


def tests_did_not_run(final: FinalVerdict) -> bool:
    return final.stage_unfinished in (S0, S1)


def run_title(candidate: Candidate) -> str:
    return RUN_TITLE[candidate.kind]


def heading(final: FinalVerdict, candidate: Candidate) -> str:
    tag = summ.clean(candidate.tag)
    title = run_title(candidate)
    if final.verdict == NO_VERDICT:
        what = "the tests did not run" if tests_did_not_run(final) else "the tests did not finish"
        return f"{title} {tag}: {what}, no verdict ({final.stage_unfinished})"
    return f"{title} {tag}: {final.verdict}"


def tests_line(final: FinalVerdict) -> str:
    if final.verdict == NO_VERDICT and tests_did_not_run(final):
        return "not run"
    return f"{final.counts.get('passed', 0)}/{final.counts.get('total', 0)} passed"


def render_final_summary(
    final: FinalVerdict, candidate: Candidate, last_green: dict[str, Any] | None, *, max_items: int, max_chars: int
) -> str:
    more = "- … and {n} more (see the junit artifacts)"
    lines = [
        f"## {heading(final, candidate)}",
        "",
        (
            f"Candidate `{summ.clean(candidate.tag)}` · digest `{summ.clean(candidate.digest)}` · "
            f"commit `{summ.clean(candidate.commit[:12])}`"
        ),
        f"Tests: {tests_line(final)} on the candidate.",
        "",
    ]
    if final.unfinished:
        lines += ["**Did not finish:**", "", *[f"- {summ.clean(step)}" for step in final.unfinished], ""]
    if final.verdict != NO_VERDICT:
        for cls in FINDING_ORDER:
            found = final.of(cls)
            lines += [f"**{FINDING_TITLE[cls]}: {len(found)}**", ""]
            if found:
                lines += [*_capped([_finding_line(f, max_chars) for f in found], max_items, more), ""]
        lines += [f"<details><summary><b>Known issues still failing: {len(final.known_failing)}</b></summary>", ""]
        if final.known_failing:
            items = [f"- `{summ.clean(nid)}` → {summ.one_line(label, max_chars)}" for nid, label in final.known_failing]
            lines += [*_capped(items, max_items, more), ""]
        lines += ["</details>", ""]
    if last_green:
        lines.append(
            f"Last green: `{summ.clean(str(last_green.get('tag', '')))}` "
            f"(`{summ.clean(str(last_green.get('digest', '')))}`)."
        )
    else:
        lines.append("Last green: none recorded yet.")
    lines += [*[summ.clean(note) for note in final.notes], f"Run: {summ.clean(candidate.run_url)}"]
    return summ.scanner.redact("\n".join(lines)) + "\n"


def render_final_slack(
    final: FinalVerdict, candidate: Candidate, *, max_items: int, max_chars: int, colours: Mapping[str, str]
) -> dict[str, Any]:
    headline = _slack_text(f"{FINAL_EMOJI[final.verdict]} {heading(final, candidate)}")
    counts = final.counts
    fields = [
        slack.field("Verdict", f"*{_slack_text(final.verdict.replace('_', ' ').lower())}*"),
        slack.field("Candidate", f"`{_slack_text(candidate.tag)}`"),
        slack.field("Digest", f"`{_slack_text(short_digest(candidate.digest))}`"),
        slack.field("Commit", slack.link(candidate.commit_url, candidate.commit[:SHORT_HASH])),
        slack.field("Tests", _slack_text(tests_line(final))),
    ]
    if final.verdict != NO_VERDICT:
        fields += [
            slack.field("Regression", str(counts.get("regression", 0))),
            slack.field("Upgrade", str(counts.get("upgrade", 0))),
            slack.field("Pre-existing", str(counts.get("pre_existing", 0))),
            slack.field("New coverage", str(counts.get("new_coverage", 0))),
            slack.field("Flaky", str(counts.get("flaky", 0))),
        ]
    sections: list[str] = []
    if final.unfinished:
        sections.append("*Did not finish*\n" + "\n".join(f"• {_slack_text(step)}" for step in final.unfinished))
    for cls in FINDING_ORDER:
        found = final.of(cls)
        if not found:
            continue
        items = []
        for finding in found:
            variants = f" ({_slack_text(', '.join(sorted(set(finding.variants))))})" if finding.variants else ""
            culprit = ""
            if finding.culprit and finding.culprit.get("url"):
                culprit = f" · {slack.link(finding.culprit['url'], 'culprit ' + finding.culprit.get('pr', ''))}"
            items.append(f"• `{_slack_text(finding.key)}`{variants}{culprit}")
        sections.append(
            f"*{_slack_text(FINDING_TITLE[cls])}*\n" + "\n".join(_capped(items, max_items, "• … and {n} more"))
        )
    sections.append(slack.link(candidate.run_url, f"{run_title(candidate)} run"))
    return slack.message(headline, sections, colour=colours[final.verdict], fields=fields)


def verdict_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="semaphore.py verdict",
        description=(
            "Colour the release regression GREEN, AMBER or RED, or say 'no verdict' when a stage did not finish, "
            "from the stage directories (s0 readiness, s1 fingerprints, s2 upgrade, s3 shards, s4 re-runs, "
            "prev_release_nodes.txt, known_issues.yaml, optional l2-culprits.json). Writes the job summary, the "
            "Slack message, a result record and the last green record, and verdict and telemetry_status to "
            "$GITHUB_OUTPUT. Exit 2 when an output cannot be written."
        ),
    )
    parser.add_argument("--stages-dir", required=True, type=Path)
    parser.add_argument("--shards", type=Path, help="shards.yaml naming the shards each instance must have run")
    parser.add_argument("--expected-shard", action="append", default=None, help="a shard id (repeatable)")
    parser.add_argument("--candidate-tag", required=True)
    parser.add_argument("--candidate-digest", required=True)
    parser.add_argument("--candidate-commit", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--commit-url", required=True)
    parser.add_argument("--slack-green", required=True, type=slack.hex_colour)
    parser.add_argument("--slack-amber", required=True, type=slack.hex_colour)
    parser.add_argument("--slack-red", required=True, type=slack.hex_colour)
    parser.add_argument("--slack-none", required=True, type=slack.hex_colour, help="#RRGGBB bar of 'no verdict'")
    parser.add_argument("--previous-last-green", type=Path)
    parser.add_argument(
        "--run-kind",
        choices=sorted(RUN_TITLE),
        default="release",
        help="release: a release candidate on rc-qa; daily: the daily build on the daily instance",
    )
    parser.add_argument(
        "--no-upgrade-check",
        action="store_true",
        help="S2 is not part of this run: a missing upgrade record is not unfinished",
    )
    parser.add_argument("--max-items", required=True, type=int)
    parser.add_argument("--max-message-chars", required=True, type=int)
    parser.add_argument("--summary-out", required=True, type=Path)
    parser.add_argument("--slack-out", required=True, type=Path)
    parser.add_argument("--result-out", required=True, type=Path)
    parser.add_argument("--last-green-out", required=True, type=Path)
    args = parser.parse_args(argv)
    if (args.shards is None) == (args.expected_shard is None):
        parser.error("give exactly one of --shards and --expected-shard")
    candidate = Candidate(
        tag=args.candidate_tag,
        digest=args.candidate_digest,
        commit=args.candidate_commit,
        run_url=args.run_url,
        commit_url=args.commit_url,
        kind=args.run_kind,
    )
    colours = {GREEN: args.slack_green, AMBER: args.slack_amber, RED: args.slack_red, NO_VERDICT: args.slack_none}
    try:
        shard_ids = args.expected_shard or [shard.id for shard in shards_mod.load_shards(args.shards)]
        final = final_verdict(args.stages_dir, expected_shards=shard_ids, upgrade_enabled=not args.no_upgrade_check)
        previous = _read_json(args.previous_last_green) if args.previous_last_green else None
    except (summ.InputError, shards_mod.ShardError) as exc:
        print(f"::error::semaphore: {exc}")
        return EXIT_UNREADABLE
    last_green = next_last_green(final.verdict, candidate, previous)
    record = {
        "verdict": final.verdict,
        "run_kind": candidate.kind,
        "telemetry_status": FINAL_TELEMETRY_STATUS[final.verdict],
        "stage_unfinished": final.stage_unfinished,
        "unfinished": final.unfinished,
        "candidate": {"tag": candidate.tag, "digest": candidate.digest, "commit": candidate.commit},
        "counts": final.counts,
        "findings": [
            {
                "class": finding.cls,
                "key": finding.key,
                "node_ids": finding.node_ids,
                "variants": sorted(set(finding.variants)),
                "message": summ.scanner.redact(finding.message),
                "culprit": finding.culprit,
            }
            for finding in final.findings
        ],
        "run_url": candidate.run_url,
    }
    try:
        args.summary_out.write_text(
            render_final_summary(
                final, candidate, last_green, max_items=args.max_items, max_chars=args.max_message_chars
            ),
            encoding="utf-8",
        )
        args.slack_out.write_text(
            json.dumps(
                render_final_slack(
                    final, candidate, max_items=args.max_items, max_chars=args.max_message_chars, colours=colours
                )
            ),
            encoding="utf-8",
        )
        args.result_out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        if last_green is not None:
            args.last_green_out.write_text(json.dumps(last_green, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"::error::semaphore: cannot write an output ({type(exc).__name__})")
        return EXIT_UNREADABLE
    _write_output({"verdict": final.verdict, "telemetry_status": FINAL_TELEMETRY_STATUS[final.verdict]})
    print(f"semaphore: {final.verdict}")
    return EXIT_OK


def shard_finished_main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="semaphore.py shard-finished",
        description=(
            "Exit 0 when the S3 shard directory (outcome.json + junit.xml) finished the way the verdict accepts it, "
            "1 with the reason on stdout when it did not."
        ),
    )
    parser.add_argument("shard_dir", type=Path)
    args = parser.parse_args(argv)
    problem, _ = shard_problem(args.shard_dir)
    if problem is None:
        return EXIT_OK
    print(summ.scanner.redact(problem))
    return 1


def main(argv: Sequence[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments[:1] == ["verdict"]:
        return verdict_main(arguments[1:])
    if arguments[:1] == ["shard-finished"]:
        return shard_finished_main(arguments[1:])
    parser = argparse.ArgumentParser(
        description=(
            "Colour the RC acceptance run RED, AMBER or GREEN from the tests artifact, known_issues.yaml and "
            "the newest successful baseline run, and write the job summary, the Slack message, a result record and the "
            "last green digest. Writes colour and telemetry_status to $GITHUB_OUTPUT. Exit 2 when an "
            "input is unreadable."
        )
    )
    parser.add_argument("--candidate-tag", required=True)
    parser.add_argument("--candidate-digest", required=True)
    parser.add_argument("--candidate-commit", required=True)
    parser.add_argument("--run-url", required=True)
    parser.add_argument("--commit-url", required=True, help="link to the candidate commit")
    parser.add_argument("--slack-green", required=True, type=slack.hex_colour, help="#RRGGBB bar of a GREEN run")
    parser.add_argument("--slack-amber", required=True, type=slack.hex_colour, help="#RRGGBB bar of an AMBER run")
    parser.add_argument("--slack-red", required=True, type=slack.hex_colour, help="#RRGGBB bar of a RED run")
    parser.add_argument("--tests-result", required=True, help="needs.tests.result")
    parser.add_argument("--tests-dir", required=True, type=Path, help="the downloaded tests artifact")
    parser.add_argument("--baseline-dir", type=Path, help="the downloaded artifact of the baseline run")
    parser.add_argument("--baseline-run-url", default="", help="link to the baseline run")
    parser.add_argument("--changed-files", type=Path, help="tests/remote files that differ between the test commits")
    parser.add_argument("--previous-last-green", type=Path, help="the last green record kept so far")
    parser.add_argument("--max-items", required=True, type=int, help="items listed per section")
    parser.add_argument("--max-message-chars", required=True, type=int, help="characters kept per failure message")
    parser.add_argument("--summary-out", required=True, type=Path)
    parser.add_argument("--slack-out", required=True, type=Path)
    parser.add_argument("--result-out", required=True, type=Path)
    parser.add_argument("--last-green-out", required=True, type=Path)
    args = parser.parse_args(arguments)
    candidate = Candidate(
        tag=args.candidate_tag,
        digest=args.candidate_digest,
        commit=args.candidate_commit,
        run_url=args.run_url,
        commit_url=args.commit_url,
    )
    colours = {GREEN: args.slack_green, AMBER: args.slack_amber, RED: args.slack_red}
    try:
        baseline = load_baseline(args.baseline_dir, args.baseline_run_url, args.changed_files)
        verdict = evaluate(candidate, tests_result=args.tests_result, tests_dir=args.tests_dir, baseline=baseline)
        previous = _read_json(args.previous_last_green) if args.previous_last_green else None
    except summ.InputError as exc:
        print(f"::error::semaphore: {exc}")
        return EXIT_UNREADABLE
    last_green = next_last_green(verdict.colour, candidate, previous)
    summary = render_summary(
        verdict, candidate, baseline, last_green, max_items=args.max_items, max_message_chars=args.max_message_chars
    )
    record = {
        "colour": verdict.colour,
        "telemetry_status": TELEMETRY_STATUS[verdict.colour],
        "candidate": {"tag": candidate.tag, "digest": candidate.digest, "commit": candidate.commit},
        "unfinished": verdict.unfinished,
        "counts": {
            "total": verdict.total,
            "passed": verdict.passed,
            "skipped": verdict.skipped,
            "regressions": len(verdict.of(CLASS_REGRESSION)),
            "already_in_production": len(verdict.of(CLASS_IN_PRODUCTION)),
            "not_compared": len(verdict.of(CLASS_NOT_COMPARED)),
            "known_failing": len(verdict.known_failing),
            "known_passing": len(verdict.known_passing),
        },
        "baseline_run_url": baseline.run_url if baseline is not None else "",
        "run_url": candidate.run_url,
    }
    try:
        args.summary_out.write_text(summary, encoding="utf-8")
        args.slack_out.write_text(
            json.dumps(render_slack(verdict, candidate, baseline, max_items=args.max_items, colours=colours)),
            encoding="utf-8",
        )
        args.result_out.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
        if last_green is not None:
            args.last_green_out.write_text(json.dumps(last_green, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"::error::semaphore: cannot write an output ({type(exc).__name__})")
        return EXIT_UNREADABLE
    _write_output({"colour": verdict.colour, "telemetry_status": TELEMETRY_STATUS[verdict.colour]})
    print(f"semaphore: {verdict.colour}")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
