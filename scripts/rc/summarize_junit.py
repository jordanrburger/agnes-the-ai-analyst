#!/usr/bin/env python3
from __future__ import annotations

import argparse
import importlib.util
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
DECISION_LINE = "Decision: a person labels the release-cut PR `rc-decision: go` or `rc-decision: no-go`."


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
    finding: str
    issue: str = ""
    note: str = ""


@dataclass
class Summary:
    total: int = 0
    passed: int = 0
    new_failures: list[Case] = field(default_factory=list)
    known_failing: list[tuple[Case, str]] = field(default_factory=list)
    known_passing: list[tuple[Case, KnownIssue]] = field(default_factory=list)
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


def load_known(path: Path | None) -> dict[str, KnownIssue]:
    if path is None:
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise InputError(f"{path}: unreadable ({type(exc).__name__})") from exc
    except yaml.YAMLError as exc:
        raise InputError(f"{path}: not valid YAML or JSON") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise InputError(f"{path}: must map test node ids to {{finding, issue, note}}")
    known: dict[str, KnownIssue] = {}
    for key, value in data.items():
        if not isinstance(key, str) or not isinstance(value, dict) or not isinstance(value.get("finding"), str):
            raise InputError(f"{path}: entry {key!r} needs a string `finding`")
        known[key] = KnownIssue(
            finding=value["finding"],
            issue=str(value.get("issue") or ""),
            note=str(value.get("note") or ""),
        )
    return known


def match_known(nid: str, known: dict[str, KnownIssue]) -> KnownIssue | None:
    if nid in known:
        return known[nid]
    base = nid.split("[", 1)[0]
    return known.get(base)


def summarize(cases: Sequence[Case], known: dict[str, KnownIssue]) -> Summary:
    summary = Summary(total=len(cases))
    for case in cases:
        entry = match_known(case.node_id, known)
        if case.outcome == "passed":
            summary.passed += 1
            if entry is not None:
                summary.known_passing.append((case, entry))
        elif case.outcome == "skipped":
            summary.skipped[first_line(case.message) or "no reason given"] += 1
        elif case.outcome == "xfailed" or entry is not None:
            label = entry.finding if entry is not None else first_line(case.message)
            summary.known_failing.append((case, label or "xfail"))
        else:
            summary.new_failures.append(case)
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
            f"- `{clean(case.node_id)}` → {clean(entry.finding)}: fixed? remove from known_issues.yaml"
            for case, entry in summary.known_passing
        ]
        lines += [*_capped(items, max_items), ""]
    lines += [f"**Skipped: {sum(summary.skipped.values())}**", ""]
    if summary.skipped:
        items = [
            f"- {count} × {one_line(reason, max_message_chars)}" for reason, count in summary.skipped.most_common()
        ]
        lines += [*_capped(items, max_items), ""]
    lines += [f"Run: {clean(run_url or 'n/a')}", DECISION_LINE]
    return scanner.redact("\n".join(lines)) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Summarize a pytest junit XML from tests/remote as markdown for a GitHub step summary: new failures "
            "first, then known issues still failing, known issues now passing, and skips grouped by reason. "
            "Every message is passed through scan_secrets and redacted. Prints the summary to stdout and, with "
            "--out, also writes it to a file. Exit 0, or 2 when an input is unreadable."
        )
    )
    parser.add_argument("--junit", required=True, type=Path, help="junit XML written by pytest --junitxml")
    parser.add_argument(
        "--known", type=Path, help="known_issues.yaml (YAML or JSON): node id -> {finding, issue, note}"
    )
    parser.add_argument("--run-url", help="link to the CI run")
    parser.add_argument("--version", help="version of the instance under test")
    parser.add_argument("--out", type=Path, help="also write the summary to this file")
    parser.add_argument("--max-items", type=int, default=8, help="items listed per section (default 8)")
    parser.add_argument(
        "--max-message-chars", type=int, default=160, help="characters kept of each failure message (default 160)"
    )
    args = parser.parse_args(argv)
    try:
        cases = parse_junit(args.junit)
        known = load_known(args.known)
    except InputError as exc:
        print(f"summarize_junit: {exc}", file=sys.stderr)
        return EXIT_UNREADABLE
    text = render(
        summarize(cases, known),
        version=args.version,
        run_url=args.run_url,
        max_items=args.max_items,
        max_message_chars=args.max_message_chars,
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
