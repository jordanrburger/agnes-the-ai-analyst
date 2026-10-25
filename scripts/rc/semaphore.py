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
NO_BASELINE_VERDICT = (
    "Without a baseline the run can be no better than AMBER, and the last green digest stays where it was."
)

TESTS_PREFIX = "tests/remote/"
TEST_MODULE_PREFIX = "test_"
TEST_MODULE_SUFFIX = ".py"
KNOWN_ISSUES_FILE = "tests/remote/known_issues.yaml"
NOT_TEST_CODE = (KNOWN_ISSUES_FILE,)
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


@dataclass(frozen=True)
class Baseline:
    cases: list[Any] | None
    run_url: str
    test_commit: str
    build_tag: str
    changed: frozenset[str]

    @property
    def shared_changes(self) -> list[str]:
        return sorted(path for path in self.changed if is_shared_test_code(path))


def test_file(node_id: str) -> str:
    return TESTS_PREFIX + node_id.split("::", 1)[0]


def is_shared_test_code(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    is_module = name.startswith(TEST_MODULE_PREFIX) and name.endswith(TEST_MODULE_SUFFIX)
    return path.startswith(TESTS_PREFIX) and not is_module and path not in NOT_TEST_CODE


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
        if comparable and outcome == "passed":
            verdict.failures.append(Failure(case.node_id, label, CLASS_REGRESSION, REASON_KNOWN_PASSES_ON_BASELINE))
            continue
        baseline_word = summ.baseline_label(outcome) if outcomes else "no baseline"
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
        return (
            f"Baseline: no successful rc-acceptance-baseline run; no failure is compared with it. {NO_BASELINE_VERDICT}"
        )
    if baseline.cases is None:
        return (
            f"Baseline: the run {baseline.run_url} left no junit report; no failure is compared with it. "
            f"{NO_BASELINE_VERDICT}"
        )
    return (
        f"Baseline: {summ.clean(baseline.build_tag or 'unknown build')}, test commit "
        f"`{summ.clean(baseline.test_commit[:12] or 'unknown')}` ({summ.clean(baseline.run_url)}); "
        f"{len(baseline.changed)} test files differ from the candidate's, and their failures are not compared."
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


def main(argv: Sequence[str] | None = None) -> int:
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
    args = parser.parse_args(argv)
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
