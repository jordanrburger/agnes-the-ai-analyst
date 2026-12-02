#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib.util
import re
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import yaml

EXIT_OK = 0
EXIT_UNREADABLE = 2
XFAIL_TYPE = "pytest.xfail"
BASELINE_FAILING = ("failed", "xfailed")
BASELINE_RAN = ("passed", "failed", "xfailed")
BASELINE_ABSENT = "absent"
REMOTE_TESTS_PREFIX = "tests/remote/"
DOMAIN_MAP = "domains.yaml"
OUTSIDE_KNOWN_NOTE = " (fails outside its known issue; the baseline did not pass, it failed only the known way)"
TRACKED_ENTRY_KEYS = ("issue", "note", "match", "intermittent")
TRACKER_ID = re.compile(r"^(?:TEAG-[1-9][0-9]*|[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+#[1-9][0-9]*)$")
UI_PAGES_ID = re.compile(
    r"^(?P<base>(?:.*/)?ui/test_pages\.py::[^\[]+)\[(?P<browser>[a-z]+)-(?P<width>[0-9]+)-(?P<page>.+)\]$"
)
INFO_LINE = "Informational: this regression never blocks the release."


def _load_scanner() -> ModuleType:
    spec = importlib.util.spec_from_file_location("rc_scan_secrets", Path(__file__).with_name("scan_secrets.py"))
    if spec is None or spec.loader is None:
        raise ImportError("scan_secrets.py not found next to summarize_junit.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


scanner = _load_scanner()


class InputError(Exception):
    pass


@dataclass(frozen=True)
class Case:
    node_id: str
    outcome: str
    message: str = ""


@dataclass(frozen=True)
class KnownIssue:
    issue: str = ""
    note: str = ""
    finding: str = ""
    intermittent: bool = False

    @property
    def label(self) -> str:
        return self.issue or self.finding


@dataclass
class Summary:
    total: int = 0
    passed: int = 0
    new_failures: list[Case] = field(default_factory=list)
    known_failing: list[tuple[Case, str]] = field(default_factory=list)
    known_passing: list[tuple[Case, KnownIssue]] = field(default_factory=list)
    outside_known: set[str] = field(default_factory=set)
    intermittent: set[str] = field(default_factory=set)
    skipped: Counter[str] = field(default_factory=Counter)


def node_id(classname: str, name: str) -> str:
    parts = [p for p in classname.split(".") if p]
    if "remote" in parts:
        parts = parts[len(parts) - parts[::-1].index("remote") :]
    module_at = next((i for i, p in enumerate(parts) if p.startswith("test_") or p.endswith("_test")), None)
    if module_at is None:
        return "::".join([*parts, name]) if parts else name
    path = "/".join(parts[: module_at + 1]) + ".py"
    return "::".join([path, *parts[module_at + 1 :], name])


def _message(element: ET.Element) -> str:
    return element.get("message") or (element.text or "")


def parse_junit(path: Path) -> list[Case]:
    try:
        root = ET.parse(path).getroot()
    except OSError as exc:
        raise InputError(f"{path}: unreadable ({type(exc).__name__})") from exc
    except ET.ParseError as exc:
        raise InputError(f"{path}: not valid junit XML ({exc})") from exc
    if root.tag not in ("testsuites", "testsuite"):
        raise InputError(f"{path}: root element is <{root.tag}>, expected <testsuites> or <testsuite>")
    cases: list[Case] = []
    for testcase in root.iter("testcase"):
        nid = node_id(testcase.get("classname", ""), testcase.get("name", ""))
        problem = testcase.find("failure")
        if problem is None:
            problem = testcase.find("error")
        skipped = testcase.find("skipped")
        if problem is not None:
            cases.append(Case(nid, "failed", _message(problem)))
        elif skipped is not None and skipped.get("type") == XFAIL_TYPE:
            cases.append(Case(nid, "xfailed", _message(skipped)))
        elif skipped is not None:
            cases.append(Case(nid, "skipped", skipped.get("message") or ""))
        else:
            cases.append(Case(nid, "passed"))
    return cases


def parse_junit_files(paths: Sequence[Path]) -> list[Case]:
    cases: list[Case] = []
    for path in paths:
        cases.extend(parse_junit(path))
    return cases


def outcomes_by_node(cases: Sequence[Case]) -> dict[str, list[str]]:
    grouped: dict[str, list[str]] = {}
    for case in cases:
        grouped.setdefault(case.node_id, []).append(case.outcome)
    return grouped


def group_key(nid: str) -> tuple[str, str]:
    match = UI_PAGES_ID.match(nid)
    if match is None:
        return nid, ""
    return f"{match['base']}[{match['page']}]", f"{match['browser']}-{match['width']}"


def load_known(path: Path | None) -> dict[str, KnownIssue]:
    if path is None:
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"{path}: unreadable ({type(exc).__name__})") from exc
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        raise InputError(f"{path}: not valid YAML or JSON") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise InputError(f"{path}: must map test node ids to {{issue, note, match}}")
    known: dict[str, KnownIssue] = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, dict):
            raise InputError(f"{path}: entry {key!r} must map issue, note and match")
        issue, finding = _text(value.get("issue")), _text(value.get("finding"))
        if not issue and not finding:
            raise InputError(f"{path}: entry {key!r} needs a string `issue` (`finding` in a list from before trackers)")
        if not isinstance(value.get("intermittent", False), bool):
            raise InputError(f"{path}: entry {key!r} takes `intermittent` as true or false")
        if value.get("intermittent") is True and not _text(value.get("match")).strip():
            raise InputError(f"{path}: entry {key!r} is `intermittent` and needs a `match`")
        if value.get("intermittent") is True:
            _compile_match(path, key, value)
        if not finding:
            _check_tracked_entry(path, key, value)
        known[key] = KnownIssue(
            issue=issue,
            note=str(value.get("note") or ""),
            finding=finding,
            intermittent=value.get("intermittent") is True,
        )
    return known


def _check_tracked_entry(path: Path, key: str, value: dict) -> None:
    if not TRACKER_ID.match(_text(value.get("issue"))) or not _text(value.get("note")).strip():
        raise InputError(f"{path}: entry {key!r} needs a tracker id in `issue` and a `note`")
    if set(value) - set(TRACKED_ENTRY_KEYS):
        raise InputError(f"{path}: entry {key!r} takes only {', '.join(TRACKED_ENTRY_KEYS)}")
    if value.get("match") is not None:
        _compile_match(path, key, value)


def _compile_match(path: Path, key: str, value: dict) -> None:
    try:
        re.compile(_text(value.get("match")) or "(")
    except (re.error, OverflowError, RecursionError) as exc:
        raise InputError(f"{path}: entry {key!r} has an invalid `match`") from exc


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def match_known(nid: str, known: dict[str, KnownIssue]) -> KnownIssue | None:
    return known.get(nid)


@dataclass
class Comparison:
    baseline: dict[str, str]
    regressions: list[Case] = field(default_factory=list)
    not_compared: list[Case] = field(default_factory=list)
    pre_existing: list[Case] = field(default_factory=list)
    fixed: list[Case] = field(default_factory=list)
    absent: int = 0

    def outcome(self, nid: str) -> str:
        return self.baseline.get(nid, BASELINE_ABSENT)


def baseline_outcomes(cases: Sequence[Case]) -> dict[str, str]:
    outcomes: dict[str, str] = {}
    for case in cases:
        if outcomes.get(case.node_id) not in BASELINE_FAILING:
            outcomes[case.node_id] = case.outcome
    return outcomes


def module_of(nid: str) -> str:
    return nid.split("::", 1)[0]


def load_changed_tests(path: Path | None) -> frozenset[str]:
    if path is None:
        return frozenset()
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise InputError(f"{path}: unreadable ({type(exc).__name__})") from exc
    changed = set()
    for line in lines:
        name = line.strip()
        if name:
            changed.add(name.removeprefix(REMOTE_TESTS_PREFIX))
    return frozenset(changed)


def failed_outside_known_issue(summary: Summary, nid: str, baseline_outcome: str, changed: frozenset[str]) -> bool:
    return (
        nid in summary.outside_known
        and baseline_outcome == "xfailed"
        and module_of(nid) not in changed
        and all(_is_test_module(path) or path == DOMAIN_MAP for path in changed)
    )


def _is_test_module(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return name.startswith("test_") and name.endswith(".py")


def compare(
    summary: Summary,
    rc_cases: Sequence[Case],
    baseline_cases: Sequence[Case],
    changed_tests: frozenset[str] = frozenset(),
) -> Comparison:
    comparison = Comparison(baseline=baseline_outcomes(baseline_cases))
    for case in summary.new_failures:
        outcome = comparison.outcome(case.node_id)
        if outcome == "passed" or failed_outside_known_issue(summary, case.node_id, outcome, changed_tests):
            comparison.regressions.append(case)
        elif outcome in BASELINE_FAILING and module_of(case.node_id) not in changed_tests:
            comparison.pre_existing.append(case)
        else:
            comparison.not_compared.append(case)
    comparison.absent = sum(1 for case in rc_cases if case.node_id not in comparison.baseline)
    comparison.fixed = [
        case
        for case in rc_cases
        if case.outcome == "passed"
        and comparison.outcome(case.node_id) in BASELINE_FAILING
        and not (case.node_id in summary.intermittent and comparison.outcome(case.node_id) == "xfailed")
    ]
    return comparison


def baseline_label(outcome: str, intermittent: bool = False) -> str:
    if outcome == "passed" and intermittent:
        return "baseline passed this time (intermittent)"
    if outcome == "passed":
        return "baseline passed: regression"
    if outcome in BASELINE_FAILING:
        return "baseline fails too"
    if outcome == "skipped":
        return "baseline skipped it"
    return "not on baseline"


def summarize(cases: Sequence[Case], known: dict[str, KnownIssue]) -> Summary:
    summary = Summary(total=len(cases))
    for case in cases:
        entry = match_known(case.node_id, known)
        if entry is not None and entry.intermittent:
            summary.intermittent.add(case.node_id)
        if case.outcome == "passed":
            summary.passed += 1
            if entry is not None and not entry.intermittent:
                summary.known_passing.append((case, entry))
        elif case.outcome == "skipped":
            summary.skipped[first_line(case.message) or "no reason given"] += 1
        elif case.outcome == "xfailed":
            label = first_line(case.message) or (entry.label if entry is not None else "")
            summary.known_failing.append((case, label or "xfail"))
        else:
            summary.new_failures.append(case)
            if entry is not None:
                summary.outside_known.add(case.node_id)
    return summary


def clean(text: str) -> str:
    return scanner.redact(text).replace("`", "'").replace("<", "&lt;").replace(">", "&gt;")


def first_line(text: str) -> str:
    lines = [line.strip() for line in clean(text).splitlines() if line.strip()]
    return lines[0] if lines else ""


def one_line(text: str, limit: int) -> str:
    first = first_line(text)
    return first if len(first) <= limit else first[: max(limit - 1, 0)] + "…"


def _capped(items: list[str], limit: int) -> list[str]:
    shown = items[:limit]
    if len(items) > limit:
        shown.append(f"- … and {len(items) - limit} more (see the junit artifact)")
    return shown


def render(
    summary: Summary,
    *,
    version: str | None,
    run_url: str | None,
    max_items: int,
    max_message_chars: int,
) -> str:
    lines = [
        f"## RC regression: {clean(version or 'unknown')} · {summary.passed}/{summary.total} passed",
        "",
        f"**New failures (not in known issues): {len(summary.new_failures)}**",
        "",
    ]
    if summary.new_failures:
        items = []
        for case in summary.new_failures:
            message = one_line(case.message, max_message_chars)
            items.append(f"- `{clean(case.node_id)}`" + (f": {message}" if message else ""))
        lines += [*_capped(items, max_items), ""]
    lines += [f"<details><summary><b>Known issues still failing: {len(summary.known_failing)}</b></summary>", ""]
    if summary.known_failing:
        items = [
            f"- `{clean(case.node_id)}` → {one_line(label, max_message_chars)}" for case, label in summary.known_failing
        ]
        lines += [*_capped(items, max_items), ""]
    lines += ["</details>", "", f"**Known issues now passing (remove from list?): {len(summary.known_passing)}**", ""]
    if summary.known_passing:
        items = [
            f"- `{clean(case.node_id)}` → {clean(entry.label)}: fixed? remove from known_issues.yaml"
            for case, entry in summary.known_passing
        ]
        lines += [*_capped(items, max_items), ""]
    lines += [f"**Skipped: {sum(summary.skipped.values())}**", ""]
    if summary.skipped:
        items = [
            f"- {count} × {one_line(reason, max_message_chars)}" for reason, count in summary.skipped.most_common()
        ]
        lines += [*_capped(items, max_items), ""]
    lines += [f"Run: {clean(run_url or 'n/a')}", INFO_LINE]
    return scanner.redact("\n".join(lines)) + "\n"


def _budgeted(
    sections: list[tuple[list[str], list[str], list[str]]], fixed: int, max_lines: int, max_items: int
) -> list[str]:
    extra = max_lines - fixed - sum(len(head) + len(tail) + (2 if items else 0) for head, items, tail in sections)
    lines: list[str] = []
    for head, items, tail in sections:
        lines += head
        if items:
            if len(items) <= max_items and len(items) - 1 <= extra:
                shown = len(items)
            else:
                shown = max(min(max_items, extra, len(items) - 1), 0)
            extra -= max(shown - 1, 0) if shown == len(items) else shown
            lines += [*_capped(items, shown), ""]
        lines += tail
    return lines


def render_compared(
    summary: Summary,
    comparison: Comparison,
    *,
    version: str | None,
    baseline_version: str | None,
    run_url: str | None,
    max_items: int,
    max_message_chars: int,
    max_lines: int,
) -> str:
    def failure_items(cases: list[Case]) -> list[str]:
        items = []
        for case in cases:
            message = one_line(case.message, max_message_chars)
            outside_known = case.node_id in summary.outside_known and comparison.outcome(case.node_id) == "xfailed"
            outside = OUTSIDE_KNOWN_NOTE if outside_known else ""
            items.append(f"- `{clean(case.node_id)}`{outside}" + (f": {message}" if message else ""))
        return items

    ran = [outcome for outcome in comparison.baseline.values() if outcome in BASELINE_RAN]
    baseline_passed = sum(1 for outcome in ran if outcome == "passed")
    if ran:
        baseline_line = (
            f"Baseline: {baseline_passed}/{len(comparison.baseline)} passed, "
            f"{len(comparison.baseline) - len(ran)} skipped; {comparison.absent} RC tests not on baseline"
        )
    else:
        baseline_line = "**Baseline ran no tests (all skipped or none): nothing could be compared.**"
    known_failing = sorted(summary.known_failing, key=lambda item: comparison.outcome(item[0].node_id) != "passed")
    known_regressed = sum(1 for case, _ in known_failing if comparison.outcome(case.node_id) == "passed")
    versions = f"RC {clean(version or 'unknown')} vs baseline {clean(baseline_version or 'unknown')}"
    header = [
        f"## RC regression: {versions} · {summary.passed}/{summary.total} passed",
        baseline_line,
        "",
        f"**New failures (not in known issues): {len(summary.new_failures)}**",
        "",
    ]
    footer = [f"Run: {clean(run_url or 'n/a')}", INFO_LINE]
    sections = [
        (
            [
                f"**Regressions (fail on RC, pass on baseline): {len(comparison.regressions)}**",
                "",
            ],
            failure_items(comparison.regressions),
            [],
        ),
        (
            [
                (
                    "**New failures the baseline could not run (skipped or absent there, or the test changed since): "
                    f"{len(comparison.not_compared)}**"
                ),
                "",
            ],
            failure_items(comparison.not_compared),
            [],
        ),
        (
            [
                f"<details><summary><b>Pre-existing (fail on RC and on baseline): {len(comparison.pre_existing)}</b></summary>",
                "",
            ],
            failure_items(comparison.pre_existing),
            ["</details>", ""],
        ),
        (
            [f"**Fixed in RC (fail on baseline, pass on RC): {len(comparison.fixed)}**", ""],
            [f"- `{clean(case.node_id)}`" for case in comparison.fixed],
            [],
        ),
        (
            [
                (
                    f"<details><summary><b>Known issues still failing: {len(known_failing)}"
                    f" ({known_regressed} pass on baseline)</b></summary>"
                ),
                "",
            ],
            [
                f"- `{clean(case.node_id)}` → {one_line(label, max_message_chars)}"
                f" · {baseline_label(comparison.outcome(case.node_id), case.node_id in summary.intermittent)}"
                for case, label in known_failing
            ],
            ["</details>", ""],
        ),
        (
            [f"**Known issues now passing (remove from list?): {len(summary.known_passing)}**", ""],
            [
                f"- `{clean(case.node_id)}` → {clean(entry.label)}: fixed? remove from known_issues.yaml"
                f" · {baseline_label(comparison.outcome(case.node_id))}"
                for case, entry in summary.known_passing
            ],
            [],
        ),
        (
            [f"**Skipped: {sum(summary.skipped.values())}**", ""],
            [f"- {count} × {one_line(reason, max_message_chars)}" for reason, count in summary.skipped.most_common()],
            [],
        ),
    ]
    body = _budgeted(sections, len(header) + len(footer), max_lines, max_items)
    return scanner.redact("\n".join([*header, *body, *footer])) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Summarize a pytest junit XML from tests/remote as markdown for a GitHub step summary: new failures "
            "first, then known issues still failing, known issues now passing, and skips grouped by reason. "
            "Every message is passed through scan_secrets and redacted. Prints the summary to stdout and, with "
            "--out, also writes it to a file. With --baseline-junit (the same test code run against the baseline "
            "instance on the previous release), each new failure is classified as a regression (passes on "
            "baseline), could not be compared (skipped or absent there, or its test file is listed in "
            "--changed-tests) or pre-existing (fails there too), and "
            "baseline failures that pass on the RC are listed as fixed in RC. Exit 0, or 2 when an input is "
            "unreadable."
        )
    )
    parser.add_argument("--junit", required=True, type=Path, help="junit XML written by pytest --junitxml")
    parser.add_argument("--known", type=Path, help="known_issues.yaml (YAML or JSON): node id -> {issue, note, match}")
    parser.add_argument("--run-url", help="link to the CI run")
    parser.add_argument("--version", help="version of the instance under test")
    parser.add_argument("--out", type=Path, help="also write the summary to this file")
    parser.add_argument("--max-items", type=int, default=8, help="items listed per section (default 8)")
    parser.add_argument(
        "--max-message-chars", type=int, default=160, help="characters kept of each failure message (default 160)"
    )
    parser.add_argument(
        "--baseline-junit",
        type=Path,
        help="junit XML of the same test code run against the baseline instance (the previous release)",
    )
    parser.add_argument("--baseline-version", help="version of the baseline instance; needs --baseline-junit")
    parser.add_argument(
        "--changed-tests",
        type=Path,
        help="file listing the test files added or changed since the baseline release, one path per line "
        "(`git diff --name-only <prev>..<commit> -- tests/remote`); their failures on both instances are "
        "not counted as pre-existing; needs --baseline-junit",
    )
    parser.add_argument(
        "--max-lines",
        type=int,
        default=60,
        help="line budget of the summary with --baseline-junit; later sections are cut first (default 60)",
    )
    args = parser.parse_args(argv)
    if args.baseline_version is not None and args.baseline_junit is None:
        parser.error("--baseline-version needs --baseline-junit")
    if args.changed_tests is not None and args.baseline_junit is None:
        parser.error("--changed-tests needs --baseline-junit")
    try:
        cases = parse_junit(args.junit)
        known = load_known(args.known)
        baseline_cases = parse_junit(args.baseline_junit) if args.baseline_junit is not None else None
        changed_tests = load_changed_tests(args.changed_tests)
    except InputError as exc:
        print(f"summarize_junit: {exc}", file=sys.stderr)
        return EXIT_UNREADABLE
    summary = summarize(cases, known)
    if baseline_cases is None:
        text = render(
            summary,
            version=args.version,
            run_url=args.run_url,
            max_items=args.max_items,
            max_message_chars=args.max_message_chars,
        )
    else:
        text = render_compared(
            summary,
            compare(summary, cases, baseline_cases, changed_tests),
            version=args.version,
            baseline_version=args.baseline_version,
            run_url=args.run_url,
            max_items=args.max_items,
            max_message_chars=args.max_message_chars,
            max_lines=args.max_lines,
        )
    if args.out is not None:
        try:
            args.out.write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"summarize_junit: cannot write {args.out} ({type(exc).__name__})", file=sys.stderr)
            return EXIT_UNREADABLE
    sys.stdout.write(text)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
